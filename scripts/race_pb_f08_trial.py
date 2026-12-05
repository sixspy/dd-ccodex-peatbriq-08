"""peatbriq-08 · 试烧可售锁争用脚本（真 localhost 双闭环）。

用法：
  python scripts/race_pb_f08_trial.py [--base http://127.0.0.1:13440]
先起服务：uvicorn app:app --port 13440
脚本会登录压砖工，建档→晾晒→机次结批→试烧→补齐热值台账与正式证，
然后两个线程同时 POST /api/trial-lots/{id}/close，断言恰一笔胜出、可售行只有一条。
"""
from __future__ import annotations

import argparse
import json
import secrets
import threading
import urllib.error
import urllib.request


def _req(base: str, method: str, path: str, token: str | None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def _do(base: str, method: str, path: str, token: str | None, body: dict | None, ctx: str):
    st, resp = _req(base, method, path, token, body)
    if st >= 300:
        raise SystemExit(f"{ctx} 失败 {st}: {resp}")
    return resp


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:13440")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    sfx = secrets.token_hex(4)

    token = _do(
        base,
        "POST",
        "/api/login",
        None,
        {"login_name": "briquer", "password": "peat-demo"},
        "login",
    )["token"]

    led = _do(
        base,
        "POST",
        "/api/ledgers",
        token,
        {"ledger_code": f"CL-RC-{sfx}", "pit_id": 2, "wet_tons": 12.0, "fibre_grade": "藓丘"},
        "ledger",
    )
    rack = _do(
        base,
        "POST",
        "/api/racks",
        token,
        {
            "rack_code": f"DR-RC-{sfx}",
            "drying_mode": "棚内翻晒",
            "ledger_ids": [led["id"]],
            "note": "race",
        },
        "rack",
    )
    _do(base, "POST", "/api/dry-readings", token, {"rack_id": rack["id"], "moisture_pct": 24.0}, "moisture")
    _do(base, "POST", f"/api/racks/{rack['id']}/close", token, {}, "close-rack")
    shift = _do(
        base,
        "POST",
        "/api/shifts",
        token,
        {
            "shift_code": f"SH-RC-{sfx}",
            "machine_id": 1,
            "rack_ids": [rack["id"]],
            "brick_plan": 400,
            "note": "race",
        },
        "shift",
    )
    _do(base, "PATCH", f"/api/shifts/{shift['id']}/bricks", token, {"brick_count": 420}, "bricks")
    _do(base, "POST", f"/api/shifts/{shift['id']}/batch", token, {}, "batch")
    lot = _do(
        base,
        "POST",
        "/api/trial-lots",
        token,
        {"lot_code": f"TL-RC-{sfx}", "shift_id": shift["id"], "planned_tons": 11.5, "note": "race"},
        "lot",
    )

    for i, mj in enumerate((19.2, 19.1)):
        _do(
            base,
            "POST",
            f"/api/trial-lots/{lot['id']}/heat-readings",
            token,
            {"mj_per_kg": mj, "moisture_pct": 22.0 - i * 0.2, "use_stub": False},
            "heat",
        )
    _do(
        base,
        "POST",
        "/api/cal-samples",
        token,
        {"shift_id": shift["id"], "mj_per_kg": 19.2, "moisture_pct": 22.0, "use_stub": False},
        "sample",
    )
    _do(
        base,
        "POST",
        "/api/certs",
        token,
        {"cert_code": f"CF-RC-{sfx}", "shift_id": shift["id"], "as_shadow": False},
        "cert",
    )

    results: list[int] = []
    guard = threading.Lock()
    barrier = threading.Barrier(2)

    def hit():
        barrier.wait()
        code = _req(base, "POST", f"/api/trial-lots/{lot['id']}/close", token, {})[0]
        with guard:
            results.append(code)

    threads = [threading.Thread(target=hit) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    sales = _req(base, "GET", "/api/sales-batches", token, None)[1]
    mine = [s for s in sales if s["lot_id"] == lot["id"]]
    print("close statuses:", sorted(results))
    print("sellable rows for lot:", len(mine))
    ok = results.count(200) == 1 and len(mine) == 1 and mine[0]["sellable"] == 1
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
