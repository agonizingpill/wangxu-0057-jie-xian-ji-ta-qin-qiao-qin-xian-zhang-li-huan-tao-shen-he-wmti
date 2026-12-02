# 借弦 · 吉他琴桥琴弦张力换套审核

近禾社区吉他教室有三架用于借还的练习琴。检查员以前用单列弦长查表预估张力，很难同时判断弦距；未开封的弦套常被多个工单预留，归还库的人也会漏附原台实测。此后端用同桥型工作台历史训练双输出回归，核对实物套装编号并记录调音，核签人确认琴可归借用架。

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://127.0.0.1:18636/health
docker compose down -v --remove-orphans
```

网关 18636，API 19636，PostgreSQL 18136。Python 3.11、FastAPI、SQL 工作队列、Redis 心跳、Nginx。契约 `/openapi.json`。在 `backend` 安装 requirements，设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`、`PROJECT_ID` 后本地启动 Uvicorn 和 `python -m core.queue_worker`。默认 `SEED_DEMO=true`。admin、operator、viewer 口令分别为 admin-wangxu-demo、operator-wangxu-demo、viewer-wangxu-demo。管理员维护台架参照和归架，操作员领套、作业和调音，三角色可查询。

1. 08:30 核对 `GT-101` 固定琴桥和 `KIT-16` 同类弦套。
2. 08:40 根据封套 `PKG-016` 开换套单，桥型不兼容时退回。
3. 09:00 历史 48 次工作台预估弦组总张力与弦距。
4. 09:40 安装时同时扫描原封套和本单工作表。
5. 10:00 首次调音 `TUNE-WRONG` 出现偏差，归架被阻止。
6. 10:15 录第二次实际调音 `TUNE-FINAL`，另一人出 `LOAN-016` 并归架。

偏最小二乘 PLS 用带内部缩放的三成分模型，输入弦长与弦套规格附件，输出张力和弦距。每类至少 20 次同桥台数据，所有输入须落在实际训练范围内。归架用最后一次现场测量，保留失败的先前测量。演示数值为仿真量测。状态在迁移 010/020、`orders.py`、`installation.py` 和 `clearance.py`。许可证见 LICENSE。

## 台架样本更正与版本追溯（迁移 040）

台架实测抄错时，更正沿用原样本号 `bench_histories.code` 就地改数，不新增样本号：管理员 `PUT /histories/{code}`（整表）或 `POST /histories/{code}/corrections`（可只给改动字段，另有 `/correction`、`/correct` 别名与顶层 `POST /corrections`）。每笔更正写入 `bench_sample_revisions` 全量数值版本，样本 `revision` 加一，并把该桥型 `bench_corpus.version` 加一；`sample_corrections` 以 `correction_id`（或 `Idempotency-Key` 头）记账，重试同一笔更正只回放原结果，不重复派活、不把样本改回旧值；不带键但数值与最近更正一致的重发同样按内容去重。`POST /corrections` 可带 `order` 在同一事务里同时提交更正与估算。

估算出单（`POST /orders/{code}/predict` 的作业完成）时，`fit_predictions` 固定 `corpus_version`、逐样本 `sample_revisions` 和实际入模的 `sample_snapshot`（含样本号、版本与数值）；`GET /predictions/{id}` 与 `/jobs/{id}` 结果均可查到这些字段（另附 `version`、`sample_version`、`samples` 别名），`GET /orders/{code}/predictions` 列出本单全部工作表。

更正生效时，仅对同一桥型 `estimate_requests` 中尚未出单（`queued`，含 worker 已领取但尚未写完的作业）的估算逐笔追加带新版本号的 `fit_string_set` 重算作业；排队中的原作业执行时即读到修正样本，算到一半的作业在拟合后发现语料版本前进会丢弃旧表并记 `superseded`，由更正派发的重算作业出修正表。其他桥型的语料版本、估算与出单不受影响，照常进行。
