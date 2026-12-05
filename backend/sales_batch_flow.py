"""销售批次：正式可售栏与试烧闭环原子绑定。调度页不得单独刷可售。"""
from __future__ import annotations

from datetime import datetime, timezone

from backend import store
from backend.policy import PolicyError


def list_batches(conn, *, only_sellable: bool = False) -> list[dict]:
    sql = """
        SELECT b.*, l.lot_code, l.closed AS lot_closed, c.cert_code, c.grade, c.status AS cert_status
        FROM sales_batches b
        JOIN trial_lots l ON l.id=b.lot_id
        JOIN calorific_certs c ON c.id=b.cert_id
    """
    if only_sellable:
        sql += " WHERE b.sellable=1 AND b.status='正式'"
    sql += " ORDER BY b.id DESC"
    return store.fetchall(conn, sql)


def get_batch(conn, batch_id: int) -> dict | None:
    return store.fetchone(
        conn,
        """
        SELECT b.*, l.lot_code, l.closed AS lot_closed, c.cert_code, c.grade, c.status AS cert_status
        FROM sales_batches b
        JOIN trial_lots l ON l.id=b.lot_id
        JOIN calorific_certs c ON c.id=b.cert_id
        WHERE b.id=?
        """,
        (batch_id,),
    )


def mark_sellable(conn, lot_id: int, actor: str) -> dict:
    """禁止入口：调度页不得单独把试烧刷成可售。

    只接受「已闭环」批次，且可售 token 必须与闭环 token 一致；
    任何绕过闭环的调用一律拒绝，绝不新增可售行。
    """
    from backend import trial_flow

    lot = trial_flow.get_lot(conn, lot_id)
    if not lot:
        raise LookupError("试烧批次不存在")
    if not lot.get("closed"):
        raise PolicyError("试烧未闭环，禁止标可售")
    batch = store.fetchone(conn, "SELECT * FROM sales_batches WHERE lot_id=?", (lot_id,))
    if not batch:
        raise PolicyError("试烧未闭环，禁止标可售")
    if not lot.get("closure_token") or batch.get("sellable_token") != lot.get("closure_token"):
        raise PolicyError("可售 token 与闭环 token 不一致，禁止标可售")
    return get_batch(conn, batch["id"])


def dispatch_batch(conn, batch_id: int, *, dispatch_code: str, tons_out: float, actor: str) -> dict:
    batch = get_batch(conn, batch_id)
    if not batch:
        raise LookupError("销售批次不存在")
    if batch.get("sellable") != 1 or batch.get("status") != "正式":
        raise PolicyError("销售批次未可售，禁止发运")
    if float(tons_out) <= 0:
        raise PolicyError("发运吨须为正")
    shipped = store.fetchone(
        conn,
        "SELECT COALESCE(SUM(tons_out),0) AS s FROM sales_dispatches WHERE batch_id=?",
        (batch_id,),
    )
    remain = float(batch["planned_tons"]) - float(shipped["s"])
    if float(tons_out) > remain + 1e-9:
        raise PolicyError("超过批次可售吨，禁止发运")

    now = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """INSERT INTO sales_dispatches(dispatch_code, batch_id, tons_out, operator, created_at)
           VALUES (?,?,?,?,?)""",
        (dispatch_code, batch_id, tons_out, actor, now),
    )
    did = cur.lastrowid
    store.write_journal(
        conn,
        actor,
        "sales.dispatch",
        f"sales_batch:{batch_id}",
        {"dispatch_id": did, "tons_out": tons_out},
    )
    conn.commit()
    return store.fetchone(
        conn,
        """
        SELECT d.*, b.batch_code, b.planned_tons
        FROM sales_dispatches d
        JOIN sales_batches b ON b.id=d.batch_id
        WHERE d.id=?
        """,
        (did,),
    )


def dividend(conn, *, rate_per_ton: float = 12.0) -> dict:
    """分红榜：只认「闭环 + 正式可售 + 实测发运」。假可售/假发运不进榜。"""
    rows = store.fetchall(
        conn,
        """
        SELECT b.batch_code, l.lot_code, c.cert_code, c.status AS cert_status,
               b.sellable, b.status AS batch_status,
               COALESCE(SUM(d.tons_out), 0) AS dispatched_tons
        FROM sales_batches b
        JOIN trial_lots l ON l.id=b.lot_id
        JOIN calorific_certs c ON c.id=b.cert_id
        LEFT JOIN sales_dispatches d ON d.batch_id=b.id
        WHERE b.sellable=1 AND b.status='正式' AND l.closed=1
        GROUP BY b.id
        HAVING dispatched_tons > 0
        ORDER BY b.id
        """,
    )
    total = round(sum(float(r["dispatched_tons"]) for r in rows) * rate_per_ton, 2)
    return {"rate_per_ton": rate_per_ton, "rows": rows, "total": total}


def board(conn) -> dict:
    batches = list_batches(conn)[:12]
    sellable = sum(1 for b in store.fetchall(conn, "SELECT sellable, status FROM sales_batches") if b.get("sellable") and b.get("status") == "正式")
    return {"batch_count": len(batches), "sellable_count": sellable, "recent": batches, "dividend": dividend(conn)}
