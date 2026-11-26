# db-instance-manager

基于 Django + DRF + Celery 的数据库实例管理系统，用于维护部门、数据库集群和实例信息，支持端口连通性探测、密码定时轮换及实例数量统计。

## 功能概览

- **基础资源管理**：部门、集群、数据库实例的增删改查（外键删除保护，集群变更部门时自动同步下属实例）。
- **TCP 端口探测**：通过 `socket` 检测实例端口可达性并返回连接耗时。
- **密码加密与轮换**：使用 `Fernet` / `MultiFernet` 对称加密存储实例密码，Celery 每 12 小时自动随机轮换密码并记录变更日志。
- **每日实例统计**：每天 `00:00`（`Asia/Shanghai`）按部门和集群维度统计实例数量并落库，支持同日重跑幂等更新。
- **请求耗时中间件**：基于 `time.perf_counter()` 记录每次请求耗时，写入响应头 `X-Request-Duration-Ms`、日志及数据库。

## 目录结构

```text
├── config/
│   ├── settings.py          # Django / DRF / Celery Beat / 日志与数据库配置
│   ├── celery.py            # Celery 实例初始化
│   └── urls.py              # Swagger (/api/docs/) 与 API 路由入口
├── apps/
│   ├── instances/
│   │   ├── models.py        # 部门树、集群、实例、密码轮换审计、每日统计模型
│   │   ├── views.py         # RESTful ViewSet、TCP 探测及手动触发动作
│   │   ├── serializers.py   # 参数校验、密码仅写不回显与事务写入
│   │   ├── services.py      # select_for_update 行锁改密与按日事务快照统计
│   │   ├── tasks.py         # 12h 密码轮换扇出子任务与 00:00 每日统计任务
│   │   ├── crypto.py        # Fernet / MultiFernet 加解密与强密码生成
│   │   ├── probe.py         # TCP 端口探测（超时上下限保护）
│   │   ├── validators.py    # IPv4 / IPv6 / 域名校验与链路本地地址拦截
│   │   └── tests.py         # 核心业务逻辑、异步任务与边界场景单元测试
│   └── common/
│       ├── middleware.py    # 全链路请求耗时统计中间件（含写库异常降级）
│       ├── exceptions.py    # ProtectedError / IntegrityError 统一 400 转换
│       └── views.py         # 请求耗时查询与汇总接口
└── docker-compose.yml       # 一键编排 Web + Redis + Celery Worker + Beat
```

## 核心设计要点

- **资产防误删与一致性**：部门 → 集群 → 实例采用 `on_delete=PROTECT` 防误删（统一转换为 400 提示），统计表采用 `CASCADE` 避免反锁空资源；集群跨部门划转时在事务内同步更新下属实例的 `department_id`，列表统计使用 `Count(..., distinct=True)` 规避多表 `JOIN` 笛卡尔积翻倍。
- **可逆加密与多密钥轮换**：数据库管控场景需还原明文执行运维连接，采用 `Fernet` 对称加密；通过 `MultiFernet` 支持逗号分隔多密钥平滑轮换，密码字段 `write_only=True` 不回显。
- **异步改密与并发控制**：每 12 小时（错峰 `00:05`/`12:05`）流式读取实例主键并扇出为单实例子任务，配合 `task_acks_late=True`、`select_for_update()` 行锁防并发覆盖，仅在最终重试耗尽时落 `FAILED` 审计避免抖动刷表。
- **每日统计幂等性**：`00:00`（`Asia/Shanghai`）分别从部门表和集群表做左外连接聚合（保留零值空部门/空集群），在 `transaction.atomic()` 内按日清理后 `bulk_create`，同日重跑严格幂等。
- **探测防护与中间件降级**：TCP 探测限制超时区间（`0.5s~10.0s`）并拦截 `169.254.x.x` 等链路本地地址；耗时中间件置于 `MIDDLEWARE` 首位且写库失败自动降级，不影响主业务响应。
- **鉴权与扩展说明**：为方便本地验收与接口调试，当前默认开放 API 访问；生产落地时可直接接入 DRF Token/JWT 或企业统一权限中心（如蓝鲸 BK-IAM）按部门维度隔离数据权限，数据库可通过 `.env` 无缝切换至 MySQL / PostgreSQL。

## 快速启动

### 1. 使用 Docker Compose

```bash
docker compose up --build -d
```

启动后访问：
- 接口文档（Swagger）：`http://127.0.0.1:8000/api/docs/`
- API 地址：`http://127.0.0.1:8000/api/v1/`

### 2. 本地运行

安装依赖（Python 3.10+）：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

初始化数据库与测试数据：

```bash
cp .env.example .env
python manage.py migrate
python manage.py seed_demo_data
```

分别启动 Web 服务与 Celery（需本地运行 Redis）：

```bash
python manage.py runserver 0.0.0.0:8000
celery -A config worker -l info
celery -A config beat -l info
```

## 常用接口

- `/api/v1/departments/`：部门 CRUD
- `/api/v1/clusters/`：集群 CRUD
- `/api/v1/instances/`：数据库实例 CRUD
- `POST /api/v1/instances/{id}/probe-tcp/`：探测指定实例 TCP 端口是否可达
- `POST /api/v1/probe-tcp/`：通用端口探测（传 `instance_id` 或 `host` + `port`）
- `POST /api/v1/instances/{id}/rotate-password/`：手动触发单实例密码轮换
- `/api/v1/rotation-logs/`：密码轮换记录查询
- `/api/v1/daily-stats/`：按部门/集群维度的每日统计查询（`POST /api/v1/daily-stats/collect/` 手动触发统计）
- `/api/v1/request-logs/`：请求耗时记录查询（`/api/v1/request-logs/summary/` 查看汇总）

调试示例（使用 `curl -i` 可同时观察响应头 `X-Request-Duration-Ms`）：

```bash
# 探测指定实例端口（id=3 为 seed_demo_data 预置的 Redis 演示实例，默认连通）
curl -i -X POST http://127.0.0.1:8000/api/v1/instances/3/probe-tcp/ \
  -H "Content-Type: application/json" \
  -d '{"timeout": 2.0}'

# 按地址和端口直接探测
curl -i -X POST http://127.0.0.1:8000/api/v1/probe-tcp/ \
  -H "Content-Type: application/json" \
  -d '{"host": "127.0.0.1", "port": 6379, "timeout": 2.0}'
```

## 运行测试

```bash
python manage.py test
```
