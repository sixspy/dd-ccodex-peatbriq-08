"""试烧热值台账：批次级氧弹平行样。空桩未联机不得引用仪器读数。"""
from __future__ import annotations

from datetime import datetime, timezone

from backend import calorimeter_stub
from backend import store
from backend.policy import PolicyError


def list_readings(conn, lot_id: int) -> list[dict]:
    return store.fetchall(
        conn,
        "SELECT * FROM trial_heat_readings WHERE lot_id=? ORDER BY seq",
        (lot_id,),
    )


def add_reading(
    conn,
    *,
    lot_id: int,
    mj_per_kg: float | None,
    moisture_pct: float | None,
    use_stub: bool,
    actor: str,
) -> dict:
    from backend import trial_flow

    lot = trial_flow.get_lot(conn, lot_id)
    if not lot:
        raise LookupError("试烧批次不存在")
    if lot.get("closed"):
        raise PolicyError("批次已闭环，禁止追加试烧热值")

    if use_stub:
        mj = calorimeter_stub.require_reading(conn)
        source = "热量计"
    else:
        if mj_per_kg is None:
            raise PolicyError("热量计空桩未联机时须手工录入试烧热值")
        mj = float(mj_per_kg)
        source = "手工"
    if moisture_pct is None:
        raise PolicyError("试烧热值须并记含水")
    moist = float(moisture_pct)

    rows = list_readings(conn, lot_id)
    seq = len(rows) + 1
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT INTO trial_heat_readings(
             lot_id, seq, mj_per_kg, moisture_pct, source, captured_at
           ) VALUES (?,?,?,?,?,?)""",
        (lot_id, seq, mj, moist, source, now),
    )
    store.write_journal(
        conn, actor, "trial.heat", f"lot:{lot_id}", {"seq": seq, "mj": mj}
    )
    conn.commit()
    return store.fetchone(
        conn,
        "SELECT * FROM trial_heat_readings WHERE lot_id=? AND seq=?",
        (lot_id, seq),
    )


def summary(conn, lot_id: int, *, min_readings: int = 2) -> dict:
    """试烧热值台账齐套校验。齐套 = 平行样足量且均为实测来源。"""
    rows = list_readings(conn, lot_id)
    if len(rows) < min_readings:
        raise PolicyError(
            "试烧热值台账不齐套：平行样不足 %d 条，禁止闭环" % min_readings
        )
    for r in rows:
        if r["source"] not in ("手工", "热量计"):
            raise PolicyError("试烧热值台账含非实测来源，禁止闭环")
    mj = sum(float(r["mj_per_kg"]) for r in rows) / len(rows)
    moist = sum(float(r["moisture_pct"]) for r in rows) / len(rows)
    return {
        "count": len(rows),
        "mj_per_kg": round(mj, 3),
        "moisture_pct": round(moist, 2),
        "rows": rows,
    }
