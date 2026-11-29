# 舞台旋转台空载模式

观浦剧院机械检测组的纯后端工作流。从空载扫频提取振幅、边带占比和相位差，用邻域密度区分稳定工况与离群轨迹。输出代表扫频点、模式成员和人工复测的边界工作点。

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18245/healthz
curl --fail http://127.0.0.1:18245/api/workflow
```

直接访问 API 使用端口 19245，通过网关使用 18245，PostgreSQL 映射至 17745。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `stage-turntable-T3.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-motor-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/motor-sweeps` 定位 `stage-turntable-T3.csv`。自有批次通过 `POST /api/motor-sweeps` 以名称和 JSON 行导入。CSV 文件通过 `POST /api/motor-sweeps/csv?name=<文件名>` 上传，请求类型为 `text/csv`。
3. 通过 `POST /api/runs` 提交 `dataset_id`、可选 `parameters` 及可选 `retest_ids`（同批留出的复测点，不参与拟合）。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。通过 `GET /api/runs/{id}/triage` 分页取得待复核项。
5. 审核员检查 DBSCAN 密度聚类 指标 `noise_fraction`。门槛为 ≤ 0.22，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

## 模型版本与签收

提交运行时可带 `retest_ids`：这些观测不参与拟合，只作为同批留出复测点。审核员先用
`PUT /api/motor-sweeps/{dataset_id}/retest/{observation_id}` 记录上游复测结论（`stable` 真/假）。

1. 审核员对已 `approve` 的运行调用 `POST /api/runs/{id}/model`。运行必须过原放行门槛
   （`noise_fraction ≤ 0.22`），且每条留出复测点都有上游结论，否则 `409`。
2. 候选模型与在用模型在同一批留出复测点上各判一次，只有**少错**（严格小于）才接班。首个版本
   没有在用模型可对照，按“暂定合格”接管并在 `comparison` 中记录其基准错误数。
3. 接班成功后旧版置为 `retired`，新版置为 `active`；同一时刻至多一个 `active`（数据库唯一索引）。
   未接班的候选保留为 `candidate`（`eligible=false`）。
4. 上游复测结论每次更新都会自动重算资格：按接班时记录的同一复测点与对照重算。失格的在用版本退到
   最近仍合格版；若没有合格版，则停发（无 `active` 版本，`POST /api/judgements` 返回 `409
   no_qualified_model`）。
5. `POST /api/judgements` 用当前在用模型对批次非复测点判稳并签发文档；`retest_only=true` 时签发
   复测点副本。`GET /api/judgements` 可查看历史，`POST /api/judgements/{id}/download` 标记下载。
6. 签收 `POST /api/judgements/{id}/sign` 必须已下载。换版时，所有已下载未签收的旧件作废
   （`voided`）；作废件须用 `POST /api/judgements/{id}/reissue` 按新模型重判后才能再下载、签收。
   已签收文档永久保留其签发时的模型号、判定与时间，换版不影响它们。

换版与签收共用同一把 PostgreSQL 事务级咨询锁：并发签收要么完整发生在换版生效前（按原号回读旧模型
与判定并签收），要么发生在换版后（旧件已作废，签收被拒）。不会出现半新半旧的状态。

| 方法 | 路径 | 角色 |
|---|---|---|
| POST | `/api/runs/{id}/model` | reviewer |
| GET | `/api/models`、`/api/models/active`、`/api/models/{id}` | 任意登录用户 |
| POST | `/api/models/revalidate` | reviewer |
| PUT/GET | `/api/motor-sweeps/{dataset_id}/retest[/{observation_id}]` | reviewer / 任意登录用户 |
| POST | `/api/judgements`、`/api/judgements/{id}/reissue` | analyst |
| GET | `/api/judgements`、`/api/judgements/{id}` | 任意登录用户 |
| POST | `/api/judgements/{id}/download` | 任意登录用户 |
| POST | `/api/judgements/{id}/sign` | reviewer |


登录请求样例

```bash
curl --fail http://127.0.0.1:18245/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-motor-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `rms_mm_s` | 0–24 |
| `sideband_ratio` | 0–1 |
| `phase_deg` | -180–180 |

调优字段为 `epsilon`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。获批模型会保存标准化幅度与整圈相位的核心样本；新扫频以“到任一核心样本的距离 ≤ `epsilon`”判稳，与拟合时 DBSCAN 的密度可达关系一致。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态、模型状态、判定与审核枚举同时见 `backend/src/enums.py`。
- 本地测试用 `cd backend && python -m pytest tests`；需一个 PostgreSQL 库（`TEST_DATABASE_URL`，默认 `postgresql://postgres@127.0.0.1:55432/lab_test`）。Redis 由 fakeredis 替代。

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
