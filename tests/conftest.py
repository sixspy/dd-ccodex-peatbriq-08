"""测试夹具：独立临时库。"""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_peatbriq.db"
    monkeypatch.setenv("PEATBRIQ_DB", str(db_path))
    import app as app_mod
    import backend.identity as identity

    app_mod._CONN = None
    identity._TOKENS.clear()
    with TestClient(app_mod.app) as c:
        yield c
    app_mod._CONN = None
    identity._TOKENS.clear()


@pytest.fixture()
def auth(client):
    r = client.post("/api/login", json={"login_name": "briquer", "password": "peat-demo"})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def fresh_batch(client, auth):
    """造一条未闭环的试烧批次，返回 lot 字典（含 id）。

    走完整前置链路：清塘 → 采掘单 → 晾晒架收杆 → 压砖机次结批 → 试烧批次登记。
    """

    def _make(*, pit_id: int | None = None, ledger_id: int | None = None) -> dict:
        if ledger_id is None:
            if pit_id is None:
                pit_id = 2
            r = client.post(
                "/api/ledgers",
                headers=auth,
                json={
                    "ledger_code": f"CL-T-{uuid.uuid4().hex[:8]}",
                    "pit_id": pit_id,
                    "wet_tons": 12.0,
                    "fibre_grade": "藓丘",
                },
            )
            assert r.status_code == 200, r.text
            ledger_id = r.json()["id"]

        rack = client.post(
            "/api/racks",
            headers=auth,
            json={
                "rack_code": f"DR-T-{uuid.uuid4().hex[:8]}",
                "drying_mode": "棚内翻晒",
                "ledger_ids": [ledger_id],
                "note": "试烧夹具",
            },
        )
        assert rack.status_code == 200, rack.text
        rack_id = rack.json()["id"]

        assert (
            client.post(
                "/api/dry-readings",
                headers=auth,
                json={"rack_id": rack_id, "moisture_pct": 24.0},
            ).status_code
            == 200
        )
        assert client.post(f"/api/racks/{rack_id}/close", headers=auth).status_code == 200

        shift = client.post(
            "/api/shifts",
            headers=auth,
            json={
                "shift_code": f"SH-T-{uuid.uuid4().hex[:8]}",
                "machine_id": 1,
                "rack_ids": [rack_id],
                "brick_plan": 400,
                "note": "试烧夹具",
            },
        )
        assert shift.status_code == 200, shift.text
        shift_id = shift.json()["id"]

        assert (
            client.patch(
                f"/api/shifts/{shift_id}/bricks",
                headers=auth,
                json={"brick_count": 420},
            ).status_code
            == 200
        )
        assert client.post(f"/api/shifts/{shift_id}/batch", headers=auth).status_code == 200

        lot = client.post(
            "/api/trial-lots",
            headers=auth,
            json={
                "lot_code": f"TL-{uuid.uuid4().hex[:8]}",
                "shift_id": shift_id,
                "planned_tons": 11.5,
                "note": "试烧夹具",
            },
        )
        assert lot.status_code == 200, lot.text
        return lot.json()

    return _make