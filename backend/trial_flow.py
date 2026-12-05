"""试烧批次与合格闭环。闭环与可售同事务：闭环未完成，销售批次表不出现可售行。"""
from __future__ import annotations

import secrets
from datetime import datetime, timezone

from backend import calorific_flow
from backend import heat_ledger
from backend import press_batch_flow
from backend import store
from backend.mutex import acquire, release, require_holder
from backend.policy import PolicyError, assert_shift_batched, grade_from_mj

TRIAL_SALE_LOCK = "试烧可售锁"
QUALIFYING_GRADES = ("优燃", "合格")


def _lock_name(lot_id: int) -> str:
    return f"{TRIAL_SALE_LOCK}:{lot_id}"


def list_lots(conn) -> list[dict]:
    return store.fetchall(
        conn,
        """
        SELECT l.*, s.shift_code, s.batched
        FROM trial_lots l
        JOIN press_shifts s ON s.id=l.shift_id
        ORDER BY l.id DESC
        """,
    )


def get_lot(conn, lot_id: int) -> dict | None:
    return store.fetchone(
        conn,
        """
        SELECT l.*, s.shift_code, s.batched
        FROM trial_lots l
        JOIN press_shifts s ON s.id=l.shift_id
        WHERE l.id=?
        """,
        (lot_id,),
    )


def get_lot_by_code(conn, lot_code: str) -> dict | None:
    return store.fetchone(
        conn,
        """
        SELECT l.*, s.shift_code, s.batched
        FROM trial_lots l
        JOIN press_shifts s ON s.id=l.shift_id
        WHERE l.lot_code=?
        """,
        (lot_code,),
    )


def create_lot(
    conn,
    *,
    lot_code: str,
    shift_id: int,
    planned_tons: float,
    note: str,
    actor: str,
) -> dict:
    shift = press_batch_flow.get_shift(conn, shift_id)
    if not shift:
        raise LookupError("机次不存在")
    if not shift.get("batched"):
        raise PolicyError("压砖机次未结批，禁止立试烧批次")
    if float(planned_tons) <= 0:
        raise PolicyError("试烧计划吨须为正")
    if get_lot_by_code(conn, lot_code):
        raise PolicyError("试烧批次号已存在")
    now = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """INSERT INTO trial_lots(
             lot_code, shift_id, planned_tons, closed, closed_at, closure_token,
             status, operator, note, created_at
           ) VALUES (?,?,?,0,'','', '试烧中',?,?,?)""",
        (lot_code, shift_id, planned_tons, actor, note, now),
    )
    lid = cur.lastrowid
    store.write_journal(
        conn, actor, "trial.open", f"lot:{lid}", {"shift_id": shift_id, "planned_tons": planned_tons}
    )
    conn.commit()
    return get_lot(conn, lid)


def _formal_qualifying_cert(conn, shift_id: int) -> dict | None:
    """机次下最新一张正式且档位合格的试烧热值证。"""
    for cert in calorific_flow.list_certs(conn):
        if int(cert["shift_id"]) != int(shift_id):
            continue
        if cert.get("is_shadow") or cert.get("status") != "正式":
            continue
        if cert.get("grade") not in QUALIFYING_GRADES:
            continue
        return cert
    return None


def close_lot(conn, lot_id: int, actor: str) -> dict:
    """闭环试烧批次：热值台账齐套 + 正式合格热值证 → 同事务生成可售行。

    禁止调度页单独把试烧刷成可售：可售行只在此处随闭环原子落库。
    """
    lot = get_lot(conn, lot_id)
    if not lot:
        raise LookupError("试烧批次不存在")
    if lot.get("closed"):
        raise PolicyError("试烧批次已闭环，禁止重复闭环")

    shift = press_batch_flow.get_shift(conn, lot["shift_id"])
    assert_shift_batched(shift or {})

    lock_name = _lock_name(lot_id)
    acquire(conn, lock_name, actor)
    try:
        require_holder(conn, lock_name, actor)
        # 抢锁后重读，防两笔并发双成
        lot = get_lot(conn, lot_id)
        if not lot or lot.get("closed"):
            raise PolicyError("试烧批次已闭环，禁止重复闭环")

        heat = heat_ledger.summary(conn, lot_id)
        cert = _formal_qualifying_cert(conn, int(lot["shift_id"]))
        if not cert:
            raise PolicyError("须绑定正式合格热值证方可闭环")
        if grade_from_mj(heat["mj_per_kg"], heat["moisture_pct"]) not in QUALIFYING_GRADES:
            raise PolicyError("试烧热值未达合格档，禁止转可售")

        now = datetime.now(timezone.utc).isoformat()
        token = secrets.token_hex(8)
        batch_code = f"SB-{lot['lot_code']}"

        conn.execute(
            """UPDATE trial_lots
               SET closed=1, closed_at=?, closure_token=?, status='已闭环', operator=?
               WHERE id=? AND closed=0""",
            (now, token, actor, lot_id),
        )
        cur = conn.execute(
            """INSERT INTO sales_batches(
                 batch_code, lot_id, cert_id, planned_tons, sellable, status,
                 sellable_token, operator, created_at, updated_at
               ) VALUES (?,?,?,?,1,'正式',?,?,?,?)""",
            (
                batch_code,
                lot_id,
                cert["id"],
                lot["planned_tons"],
                token,
                actor,
                now,
                now,
            ),
        )
        bid = cur.lastrowid
        store.write_journal(
            conn,
            actor,
            "trial.close",
            f"lot:{lot_id}",
            {"sales_batch": bid, "cert_id": cert["id"], "token": token},
        )
        # 闭环标记与可售行同事务提交
        conn.commit()
        return {
            "lot": get_lot(conn, lot_id),
            "sales_batch": sales_batch_flow.get_batch(conn, bid),
            "heat": heat,
        }
    finally:
        release(conn, lock_name, actor)


# 延迟导入避免循环
from backend import sales_batch_flow  # noqa: E402


def board(conn) -> dict:
    lots = list_lots(conn)[:12]
    closed = sum(1 for l in store.fetchall(conn, "SELECT closed FROM trial_lots") if l.get("closed"))
    return {"lot_count": len(lots), "closed_count": closed, "recent": lots}
