"""压砖结批与热值出证写口互斥。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from backend import store


def acquire(conn, lock_name: str, actor: str, ttl_seconds: int = 120) -> dict:
    """原子抢锁：单条 upsert 的 rowcount 判定胜负，避免读后写双成。

    同一持锁人再次抢同一把锁视为争用落败（不重入），防止同账号双开记两笔。
    """
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(seconds=ttl_seconds)).isoformat()
    cur = conn.execute(
        """
        INSERT INTO mutex_holders(lock_name, holder, generation, expires_at)
        VALUES (?,?,1,?)
        ON CONFLICT(lock_name) DO UPDATE SET
          holder=excluded.holder,
          generation=mutex_holders.generation + 1,
          expires_at=excluded.expires_at
        WHERE mutex_holders.holder != excluded.holder
          AND mutex_holders.expires_at <= ?
        """,
        (lock_name, actor, expires, now.isoformat()),
    )
    won = cur.rowcount == 1
    conn.execute(
        "INSERT INTO mutex_traces(lock_name, actor, outcome, created_at) VALUES (?,?,?,?)",
        (lock_name, actor, "won" if won else "lost", now.isoformat()),
    )
    conn.commit()
    if not won:
        raise HTTPException(status_code=409, detail="互斥锁被占用")
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    return {
        "lock_name": lock_name,
        "holder": actor,
        "generation": int(held["generation"]),
        "expires_at": held["expires_at"],
    }


def release(conn, lock_name: str, actor: str) -> dict:
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    if not held:
        return {"ok": True}
    if held["holder"] != actor:
        raise HTTPException(status_code=403, detail="非持锁人")
    conn.execute("DELETE FROM mutex_holders WHERE lock_name=?", (lock_name,))
    conn.commit()
    return {"ok": True}


def require_holder(conn, lock_name: str, actor: str) -> dict:
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    if not held or held["holder"] != actor:
        raise HTTPException(status_code=409, detail="未持锁不得写正式行")
    return held


def list_state(conn) -> dict:
    return {
        "holders": store.fetchall(conn, "SELECT * FROM mutex_holders"),
        "traces": store.fetchall(
            conn, "SELECT * FROM mutex_traces ORDER BY id DESC LIMIT 80"
        ),
    }