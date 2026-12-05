"""peatbriq-08 · 假可售 / 假热值齐 / 假发运 不得挂分红。

主旨：任何一条假象都不得在分红榜上出现。分红只认「闭环 + 正式可售 + 实测发运」。
"""
from __future__ import annotations


from pb_f08_trial_sale import _add_heat, _cert, _dividend, _eligible, _sales, _sample


def _open_batches(client, auth):
    return client.get("/api/sales-batches", headers=auth).json()


def test_mirage_sellable_without_closure_gets_no_dividend(client, auth, fresh_batch):
    lot = fresh_batch()
    # 先补齐热值台账+正式证，但拒绝用 mark-sellable 绕开闭环
    _eligible(client, auth, lot)
    r = client.post(
        "/api/sales-batches/mark-sellable", headers=auth, json={"lot_id": lot["id"]}
    )
    assert r.status_code == 400
    assert "未闭环" in r.json()["detail"]
    assert _sales(client, auth) == []
    assert _dividend(client, auth)["rows"] == []


def test_fake_heat_completeness_cannot_close(client, auth, fresh_batch):
    lot = fresh_batch()
    # 热值台账混入非实测来源（use_stub 未联机则失败；这里空桩直接应拒）
    assert (
        client.post(
            "/api/trial-lots/%d/heat-readings" % lot["id"],
            headers=auth,
            json={"use_stub": True},
        ).status_code
        == 400
    )
    # 单条读数太少
    assert _add_heat(client, auth, lot["id"], 19.2, 22.0).status_code == 200
    assert client.post("/api/trial-lots/%d/close" % lot["id"], headers=auth).status_code == 400
    # 次品档热值仍不合格：热值齐但证不合格
    assert _add_heat(client, auth, lot["id"], 15.5, 28.0).status_code == 200
    assert _sample(client, auth, lot["shift_id"], 15.5, 28.0).status_code == 200
    cert = _cert(client, auth, lot["shift_id"], "CF-D-%d" % lot["id"])
    assert cert.status_code == 200, cert.text
    assert cert.json()["grade"] in ("次品", "拒收")
    r = client.post("/api/trial-lots/%d/close" % lot["id"], headers=auth)
    assert r.status_code == 400
    assert "合格" in r.json()["detail"]
    assert _sales(client, auth) == []
    assert _dividend(client, auth)["rows"] == []


def test_fake_heat_grade_cannot_close_even_with_qualifying_cert(client, auth, fresh_batch):
    """试烧热值台账实测为次品，机次正式证却合格：试烧台账口径优先，禁止闭环。"""
    lot = fresh_batch()
    # 试烧台账两条实测次品
    assert _add_heat(client, auth, lot["id"], 15.5, 28.0).status_code == 200
    assert _add_heat(client, auth, lot["id"], 15.4, 28.5).status_code == 200
    # 机次正式证走合格档（别处采样）
    assert _sample(client, auth, lot["shift_id"], 19.2, 22.0).status_code == 200
    cert = _cert(client, auth, lot["shift_id"], "CF-Q2-%d" % lot["id"])
    assert cert.status_code == 200, cert.text
    assert cert.json()["grade"] in ("优燃", "合格")
    r = client.post("/api/trial-lots/%d/close" % lot["id"], headers=auth)
    assert r.status_code == 400
    assert "合格" in r.json()["detail"]
    assert _sales(client, auth) == []


def test_fake_dispatch_on_unclosed_batch_is_rejected(client, auth, fresh_batch):
    lot = fresh_batch()
    # 未闭环：没有任何销售批次，拿伪造批次 id 发运应 404
    r = client.post(
        "/api/sales-batches/999/dispatch",
        headers=auth,
        json={"dispatch_code": "SP-FAKE", "tons_out": 3.0},
    )
    assert r.status_code == 404
    assert _dividend(client, auth)["rows"] == []

    # 闭环后正常批次存在，但发运吨不能为负/零或超过可售吨
    _eligible(client, auth, lot)
    closed = client.post("/api/trial-lots/%d/close" % lot["id"], headers=auth)
    assert closed.status_code == 200, closed.text
    bid = closed.json()["sales_batch"]["id"]

    assert (
        client.post(
            "/api/sales-batches/%d/dispatch" % bid,
            headers=auth,
            json={"dispatch_code": "SP-NEG", "tons_out": -1.0},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/sales-batches/%d/dispatch" % bid,
            headers=auth,
            json={"dispatch_code": "SP-OVER", "tons_out": 99.0},
        ).status_code
        == 400
    )
    assert _dividend(client, auth)["rows"] == []


def test_dividend_only_counts_real_dispatched_tons(client, auth, fresh_batch):
    lot = fresh_batch()
    _eligible(client, auth, lot)
    closed = client.post("/api/trial-lots/%d/close" % lot["id"], headers=auth)
    assert closed.status_code == 200
    bid = closed.json()["sales_batch"]["id"]

    # 闭环后、未发运：分红为零
    assert _dividend(client, auth)["rows"] == []
    assert _dividend(client, auth)["total"] == 0

    ok = client.post(
        "/api/sales-batches/%d/dispatch" % bid,
        headers=auth,
        json={"dispatch_code": "SP-OK", "tons_out": 4.0},
    )
    assert ok.status_code == 200
    rows = _dividend(client, auth)["rows"]
    assert len(rows) == 1
    assert rows[0]["dispatched_tons"] == 4.0
    assert rows[0]["cert_status"] == "正式"
