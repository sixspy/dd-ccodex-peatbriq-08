"""peatbriq-08 · 试烧转可售落库命运（甲：闭环与可售同事务）。

主链路：试烧热值批次不得被调度页单独刷成可售。
本文件只认甲案落库不变量：
  - 可售标记与试烧合格闭环同一事务；
  - 闭环未完成时，销售批次表不存在可售行；
  - 合格须有热值台账齐套 + 正式合格热值证。
"""
from __future__ import annotations


def _add_heat(client, auth, lot_id: int, mj: float, moist: float):
    return client.post(
        "/api/trial-lots/%d/heat-readings" % lot_id,
        headers=auth,
        json={"mj_per_kg": mj, "moisture_pct": moist},
    )


def _sample(client, auth, shift_id: int, mj: float, moist: float):
    return client.post(
        "/api/cal-samples",
        headers=auth,
        json={"shift_id": shift_id, "mj_per_kg": mj, "moisture_pct": moist, "use_stub": False},
    )


def _cert(client, auth, shift_id: int, code: str, *, shadow: bool = False):
    return client.post(
        "/api/certs",
        headers=auth,
        json={"cert_code": code, "shift_id": shift_id, "as_shadow": shadow},
    )


def _sales(client, auth):
    return client.get("/api/sales-batches", headers=auth).json()


def _dividend(client, auth):
    return client.get("/api/dividend", headers=auth).json()


def _eligible(client, auth, lot: dict, *, mj: float = 19.2, moist: float = 22.0):
    """补齐热值台账与正式合格热值证，返回热值证 id。"""
    assert _add_heat(client, auth, lot["id"], mj, moist).status_code == 200
    assert _add_heat(client, auth, lot["id"], mj - 0.1, moist - 0.2).status_code == 200
    assert _sample(client, auth, lot["shift_id"], mj, moist).status_code == 200
    cert = _cert(client, auth, lot["shift_id"], "CF-T-%d" % lot["id"])
    assert cert.status_code == 200, cert.text
    return cert.json()["id"]


def test_unclosed_trial_never_grows_sellable_row(client, auth, fresh_batch):
    """甲案回归：未闭环却标可售——销售批次表不得新增可售行。"""
    lot = fresh_batch()
    assert lot["closed"] == 0

    assert _sales(client, auth) == []

    mark = client.post(
        "/api/sales-batches/mark-sellable", headers=auth, json={"lot_id": lot["id"]}
    )
    assert mark.status_code == 400, mark.text
    assert "未闭环" in mark.json()["detail"]

    assert _sales(client, auth) == []
    dvd = _dividend(client, auth)
    assert dvd["rows"] == []
    assert dvd["total"] == 0

    detail = client.get("/api/trial-lots/%d" % lot["id"], headers=auth).json()
    assert detail["closed"] == 0
    assert detail["status"] != "可售"
    assert detail["sales_batch"] is None


def test_close_rejected_when_heat_ledger_incomplete(client, auth, fresh_batch):
    lot = fresh_batch()
    # 先备好正式合格热值证，确保拒绝原因只能是热值台账不齐套
    assert _sample(client, auth, lot["shift_id"], 19.2, 22.0).status_code == 200
    cert = _cert(client, auth, lot["shift_id"], "CF-Q-%d" % lot["id"])
    assert cert.status_code == 200, cert.text
    assert cert.json()["grade"] in ("优燃", "合格")

    r = client.post("/api/trial-lots/%d/close" % lot["id"], headers=auth)
    assert r.status_code == 400
    assert "台账" in r.json()["detail"]
    assert "热值证" not in r.json()["detail"]
    assert _sales(client, auth) == []

    # 仅一条读数仍不齐套
    assert _add_heat(client, auth, lot["id"], 19.2, 22.0).status_code == 200
    r = client.post("/api/trial-lots/%d/close" % lot["id"], headers=auth)
    assert r.status_code == 400
    assert "台账" in r.json()["detail"]
    assert _sales(client, auth) == []


def test_close_rejected_without_formal_qualifying_cert(client, auth, fresh_batch):
    lot = fresh_batch()
    assert _add_heat(client, auth, lot["id"], 19.2, 22.0).status_code == 200
    assert _add_heat(client, auth, lot["id"], 19.1, 21.8).status_code == 200

    # 无证
    r = client.post("/api/trial-lots/%d/close" % lot["id"], headers=auth)
    assert r.status_code == 400
    assert "热值证" in r.json()["detail"]

    # 影子证不算合格闭环
    assert _sample(client, auth, lot["shift_id"], 19.2, 22.0).status_code == 200
    shadow = _cert(client, auth, lot["shift_id"], "CF-S-%d" % lot["id"], shadow=True)
    assert shadow.status_code == 200, shadow.text
    r = client.post("/api/trial-lots/%d/close" % lot["id"], headers=auth)
    assert r.status_code == 400
    assert _sales(client, auth) == []


def test_close_atomic_then_sellable_and_dividend(client, auth, fresh_batch):
    lot = fresh_batch()
    cert_id = _eligible(client, auth, lot)

    closed = client.post("/api/trial-lots/%d/close" % lot["id"], headers=auth)
    assert closed.status_code == 200, closed.text
    body = closed.json()
    assert body["lot"]["closed"] == 1
    assert body["lot"]["status"] == "已闭环"
    assert body["sales_batch"]["sellable"] == 1
    assert body["sales_batch"]["status"] == "正式"
    assert body["sales_batch"]["cert_id"] == cert_id
    assert body["sales_batch"]["sellable_token"] == body["lot"]["closure_token"]

    sales = _sales(client, auth)
    assert len(sales) == 1
    assert sales[0]["sellable"] == 1 and sales[0]["status"] == "正式"
    assert sales[0]["lot_id"] == lot["id"]

    detail = client.get("/api/trial-lots/%d" % lot["id"], headers=auth).json()
    assert detail["sales_batch"]["id"] == body["sales_batch"]["id"]

    # 可售批次可发运并挂分红
    disp = client.post(
        "/api/sales-batches/%d/dispatch" % body["sales_batch"]["id"],
        headers=auth,
        json={"dispatch_code": "SP-T-1", "tons_out": 5.0},
    )
    assert disp.status_code == 200, disp.text
    dvd = _dividend(client, auth)
    assert len(dvd["rows"]) == 1
    assert dvd["rows"][0]["batch_code"] == body["sales_batch"]["batch_code"]
    assert dvd["rows"][0]["dispatched_tons"] == 5.0
    assert dvd["total"] == 5.0 * dvd["rate_per_ton"]


def test_second_close_does_not_duplicate_sellable(client, auth, fresh_batch):
    lot = fresh_batch()
    _eligible(client, auth, lot)
    first = client.post("/api/trial-lots/%d/close" % lot["id"], headers=auth)
    assert first.status_code == 200
    second = client.post("/api/trial-lots/%d/close" % lot["id"], headers=auth)
    assert second.status_code == 400
    assert "已闭环" in second.json()["detail"]
    assert len(_sales(client, auth)) == 1


def test_viewer_cannot_close_or_mark(client, auth, fresh_batch):
    lot = fresh_batch()
    r = client.post("/api/login", json={"login_name": "viewer", "password": "peat-demo"})
    viewer = {"Authorization": "Bearer " + r.json()["token"]}
    assert client.post("/api/trial-lots/%d/close" % lot["id"], headers=viewer).status_code == 401
    assert (
        client.post(
            "/api/sales-batches/mark-sellable", headers=viewer, json={"lot_id": lot["id"]}
        ).status_code
        == 401
    )
