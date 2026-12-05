"""peatbriq-08 · 试烧可售锁争用：双标不得双成。

并发闭环同一试烧批次，只允许一笔胜出并落一条可售行；落败笔只留痕迹，不出可售行。
"""
from __future__ import annotations

import threading

from pb_f08_trial_sale import _eligible


def _race(fn, n=2):
    """n 个线程同时执行 fn(i)，收集 (ok, result)。"""
    results: list[tuple[bool, object]] = [None] * n  # type: ignore[list-item]
    barrier = threading.Barrier(n)

    def worker(i: int):
        barrier.wait()
        try:
            results[i] = (True, fn(i))
        except Exception as e:  # noqa: BLE001
            results[i] = (False, e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_concurrent_close_only_one_closure_wins(client, auth, fresh_batch):
    lot = fresh_batch()
    _eligible(client, auth, lot)

    def post_close(_i: int):
        r = client.post("/api/trial-lots/%d/close" % lot["id"], headers=auth)
        return r.status_code

    outcomes = _race(post_close)
    codes = [o[1] for o in outcomes if o[0]]
    # 一笔胜出，另一笔被拒（已闭环 400 或锁占用 409），绝不两笔 200
    assert codes.count(200) == 1, outcomes
    assert all(c in (200, 400, 409) for c in codes), outcomes

    sales = client.get("/api/sales-batches", headers=auth).json()
    assert len(sales) == 1, sales
    assert sales[0]["sellable"] == 1 and sales[0]["status"] == "正式"

    lot_detail = client.get("/api/trial-lots/%d" % lot["id"], headers=auth).json()
    assert lot_detail["closed"] == 1

    traces = client.get("/api/mutex", headers=auth).json()["traces"]
    lock_traces = [t for t in traces if t["lock_name"] == "试烧可售锁:%d" % lot["id"]]
    assert lock_traces, "试烧可售锁应有争用痕迹"
    assert any(t["outcome"] == "won" for t in lock_traces)
