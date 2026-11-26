# db-instance-manager

基于 Django + DRF + Celery 的数据库实例管理系统，用于维护部门、数据库集群和实例信息，支持端口连通性探测、密码定时轮换及实例数量统计。

## 功能概览

- **基础资源管理**：部门、集群、数据库实例的增删改查（外键删除保护，集群变更部门时自动同步下属实例）。
- **TCP 端口探测**：通过 `socket` 检测实例端口可达性并返回连接耗时。
- **密码加密与轮换**：使用 `Fernet` 对称加密存储实例密码，Celery 每 12 小时自动随机轮换密码并记录变更日志。
- **每日实例统计**：每天 `00:00`（`Asia/Shanghai`）按部门和集群维度统计实例数量并落库，支持同日重跑幂等更新。
- **请求耗时中间件**：基于 `time.perf_counter()` 记录每次请求耗时，写入响应头 `X-Request-Duration-Ms`、日志及数据库。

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

调试示例：

```bash
# 探测指定实例端口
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
