# peatbriq · 泥炭压砖燃料台

**所属领域**：其它垂类  
**子方向**：泥炭·压砖结批与热值检定发运

贯通湿基采掘登记 → 晾晒含水采集 → 压砖机次结批 → 热值检定出证 → 垛码入库 → 发运扣垛吨。

## 技术栈

- FastAPI + SQLite（环境变量 `PEATBRIQ_DB`，默认 `data/peatbriq.db`）
- Vue 3 CDN（顶栏导航）+ 静态多页 + 原生 JS 表单，泥炭褐/苔藓绿英雄区
- Docker 单服务，宿主机端口 **13440**

## 演示账号

| 工号 | 口令 | 角色 |
| --- | --- | --- |
| `briquer` | `peat-demo` | 压砖工（可写） |
| `viewer` | `peat-demo` | 只读巡察 |

## 一键起（交付）

```bash
cd projects/30-peatbriq
docker compose up -d --build
```

浏览器打开 http://localhost:13440/login.html

## 本机开发 / 测试

```bash
cd projects/30-peatbriq
pip install -r requirements.txt
uvicorn app:app --reload --port 13440
pytest -q
python scripts/loc_count.py
```

## 业务不变量

1. 采掘塘未核清湿吨 → 禁止挂晾晒架次  
2. 晾晒架未收杆 → 禁止接入压砖机次  
3. 机次未结批 → 禁止出具**正式**热值证（影子证可试算）  
4. 无合格正式热值证 → 禁止垛入库与发运扣吨  
5. 外置氧弹热量计 / 含水快测仪默认为空桩，须联机或手工录入并留痕  
6. 试烧批次转可售：可售标记与试烧合格闭环**同一事务**；闭环未完成，销售批次表不出现可售行  
7. 试烧合格闭环须「热值台账齐套（平行样≥2 且均实测）+ 正式合格热值证」；调度页不得单独把试烧刷成可售  
8. 分红只认「闭环 + 正式可售 + 实测发运吨」；假可售 / 假热值齐 / 假发运均不进榜

## 后端模块（≥5）

`cut_flow` `dry_flow` `press_batch_flow` `calorific_flow` `stack_flow` `ship_flow`  
`trial_flow` `sales_batch_flow` `heat_ledger` · `calorimeter_stub` `moisture_stub` · `store` `identity` `mutex` `policy` · `peat_rules` `domain_ref`

## 前端视图（≥3）

总览、湿基采掘、晾晒含水、机次结批、热值检定、垛码入库、发运扣垛、外置空桩、试烧闭环、销售调度（10 页）

## 争用脚本

```bash
uvicorn app:app --port 13440 &
python scripts/race_pb_f08_trial.py --base http://127.0.0.1:13440
```

脚本双线程并发闭环同一试烧批次，断言恰一笔胜出、可售行仅一条（peatbriq-08 锁争用）。