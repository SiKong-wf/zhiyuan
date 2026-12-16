# 知源 · 课程知识库 RAG 与学情联动助手

独立部署的在线图文专栏学习平台与课程 RAG 助教，包含 **Java Spring Boot 业务后端**、**Python FastAPI 检索与问答服务**、**Vue 3 阅读与工程控制台**，通过 PostgreSQL（`pgvector`）、Redis 与 RabbitMQ 串联阅读进度合并写、整书 Markdown 拆章入库与权限隔离检索。

## 架构与端口规划

| 服务 | 技术栈 | 端口 | 核心职责 |
| :--- | :--- | :--- | :--- |
| **前端工作台** | Vue 3 + TypeScript + Vite + Tailwind CSS | `5178` | 课程广场、三栏阅读台、划词问助教、检索链路透视面板、AI 随堂自测、私有笔记/错题本、RAG 评测台、心跳压测台 |
| **Java 业务服务** | Java 17 + Spring Boot 3 | `8088` | JWT 认证与 RBAC、课程/讲义管理、Markdown 单节与整书上传、本地消息表（Outbox 租约 + Broker Confirm）、Redis+Lua 心跳增量合并写与幂等落库、按用户配额限流与私有笔记 |
| **AI / RAG 服务** | Python 3.11 + FastAPI | `8008` | Markdown 细粒度切片与版本化向量入库、SQL 双层权限过滤、向量+全文 RRF 融合、条件触发 Cross-Encoder 重排、按版本动态邻居窗口扩展、L0 摘要直通缓存、随堂出题/批改与 60 题分级评测 |
| **PostgreSQL + pgvector** | `pgvector/pgvector:pg16` | `5433` | 业务表、公有切片表、哈希分区私有笔记表、月分区查询日志与迁移版本表 `zhiyuan_schema_history` |
| **Redis** | `redis:7-alpine` | `6380` | 按小节隔离的阅读快照、未提交增量缓冲 Hash、滑动窗口限流与按日 Token 配额、摘要缓存 |
| **RabbitMQ** | `rabbitmq:3-management-alpine` | `5673` / `15673` | 异步文档同步与整书扇出队列（配置 `zhiyuan.rag.dlx` 死信交换机与 `zhiyuan.rag.sync.dlq` 死信队列） |

## 典型问答与证据示例

场景：学员已购《高并发 Redis 核心原理与实战》，当前正在阅读第 104 节《3.1 Redisson 分布式锁与看门狗续期剖析》，在助教侧栏提问 **“为什么要用 Lua 脚本？”**：

> **检索链路**：SQL 权限下推 `course_id IN [1, 2] OR is_free = true` → 双路召回（向量 + PostgreSQL `TSVECTOR` GIN）→ RRF 融合并结合当前小节（104）适度提权 → 命中 `104` 节切片并按 `index_version` 扩展相邻窗口。
>
> **引用证据 `[1]`**（《高并发 Redis 核心原理与实战》 / `3.1 Redisson 分布式锁与看门狗续期剖析`）：
> “Redisson 使用 Redis `Hash` 结构存储锁：Key 是锁名称，Field 是 `UUID:threadId`，Value 是重入次数。加锁和解锁都封装在 Lua 脚本中，在 Redis 单线程中原子执行，杜绝了‘判断归属’与‘删除锁’之间的竞态窗口。”
>
> **助教回答要点**：Redisson 通过 Lua 脚本在 Redis 单线程中原子执行“校验锁归属 + 增减重入计数/删除锁”，避免普通多命令在判断与删除之间被其他客户端插队误删锁 `[1]`。

## 环境依赖

- Docker Desktop（用于 PostgreSQL、Redis、RabbitMQ）
- Java 17 + Maven 3.9+
- Python 3.11+（建议在 `ai-service/.venv` 中安装依赖）
- Node.js 20+ 与 npm

## 安装与从空库启动（全链路）

### 1. 配置环境变量与启动基础设施（含自动迁移）

```powershell
# 复制环境变量模板（按需填写 DEEPSEEK_API_KEY 与 JWT_SECRET）
Copy-Item .env.example .env

# 启动 PostgreSQL、Redis、RabbitMQ，并自动执行 zhiyuan-migrate 建库/升级任务
docker compose up -d
```

> **全新空库 vs 已有库升级**：
> - `zhiyuan-migrate` 容器（以及本地脚本 `infra/migrate.py`）通过 `zhiyuan_schema_history` 记录版本。
> - 空库时按 `init.sql` → `02`..`11` 顺序初始化；已有未建史库时自动基线已存在结构，仅增量执行未落库迁移，**不会**在已有库上盲目重放历史脚本。
> - 如需在宿主机手动执行或核验迁移：
>   ```powershell
>   .\ai-service\.venv\Scripts\python.exe infra\migrate.py
>   ```

### 2. 安装 Python 依赖与准备本地模型

```powershell
cd ai-service
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt -r requirements-dev.txt
```

首次运行向量化与重排会自动下载并缓存 FastEmbed 模型（国内环境默认使用 `HF_ENDPOINT=https://hf-mirror.com`）：
- Embedding：`BAAI/bge-small-zh-v1.5`（512 维）
- Reranker：`BAAI/bge-reranker-v2-m3-int8`（INT8 ONNX）

如需提前预热本地缓存，可执行：

```powershell
.\ai-service\.venv\Scripts\python.exe -c "from app.rag.embedder import embedder; from app.rag.reranker import reranker; print(embedder.backend_name, reranker.backend_name)"
```

> 说明：默认 `ALLOW_HASH_FALLBACK=false`，当 Embedding 模型不可用时不会静默写入不兼容的哈希向量，检索会降级为 PostgreSQL 全文关键词检索，向量入库会显式暂停报错。

### 3. 启动业务后端、AI 服务与前端

```powershell
# 终端 1：启动 Java Spring Boot 业务服务 (:8088)
cd backend-java
mvn spring-boot:run

# 终端 2：启动 Python FastAPI AI 服务 (:8008)
cd ai-service
$env:DEEPSEEK_API_KEY="你的密钥（仅生成/出题/批改需要；纯检索评测可留空）"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8008

# 终端 3：安装并启动 Vue 3 前端 (:5178)
cd frontend
npm.cmd ci
npm.cmd run dev -- --host 0.0.0.0 --port 5178
```

打开 http://localhost:5178 即可访问。预置演示账号（默认密码 `zhiyuan123`）：
- `xiaoming`（已购课程 1，日配额 60,000 tokens）
- `guest`（未购付费课，日配额 20,000 tokens）
- `xiaohong`（已购课程 1 & 2，日配额 120,000 tokens）
- `admin`（管理员，日配额 120,000 tokens，可访问知识库工程台）

如需整套容器化启动（`zhiyuan-backend` 与 `zhiyuan-ai` 均等待 `zhiyuan-migrate` 完成后就绪）：

```powershell
docker compose -f docker-compose.prod.yml up -d --build
```

## 实测数据（本地全链路可复现）

> 说明：以下数据均基于当前仓库 `v3.5`（数据库迁移 `v11`）在本地 Docker（PostgreSQL 16 + pgvector / Redis 7 / RabbitMQ 3）环境下实测得到，所有脚本均在仓库内可直接复测。

### 1. 心跳合并写三场景压测（`infra/loadtest/compare_direct_vs_coalesced.py`）

测试条件：每场景 300 次 HTTP 心跳请求、24 并发，发送完毕后等待 Redis `pending + processing` 完全排空，并校验 PostgreSQL `user_lesson_progress.stay_seconds` 增量误差严格为 `0s`。

| 场景 | 请求数 / 独立用户-小节对 | 实际落库行数 / 事务数 | DB 写入量降幅 | 累计时长误差 | HTTP 吞吐 / P95 / P99 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **单热点**（`hotspot`，首轮冷启动） | 300 / 1 | 1 行 / 1 事务 | **99.67%** | **0s** (1500/1500) | 588 QPS / 119.2ms / 124.8ms |
| **多用户多小节**（`multi_user`） | 300 / 12 | 12 行 / 1 事务 | **96.0%** | **0s** (1500/1500) | **1,132 QPS** / 33.6ms / 43.1ms |
| **切课突发**（`lesson_switch`） | 300 / 9 | 9 行 / 1 事务 | **97.0%** | **0s** (900/900) | **1,181 QPS** / 32.6ms / 36.0ms |

### 2. 60 题分层 RAG 检索评测（`ai-service/app/rag/evaluator.py`）

测试条件：本地预置 13 节讲义（56 个版本化课程切片 + 私有笔记分区），预热 `BAAI/bge-small-zh-v1.5` 与 `BAAI/bge-reranker-v2-m3-int8` 后执行 60 题分层评测集（35 Dev / 25 Holdout；含 46 道可答题、6 道跨节反例、6 道权限红队、8 道超纲拒答）。

| 检索策略 | 全集 Hit@1 (46题) | 独立测试集 Hit@1 (20题) | MRR@5 | 证据召回@5 | 跨节反例 (6题) | 越权泄露 / 超纲拒答 | 检索耗时 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **纯向量基线**（`vector_only`） | 82.6% | 80.0% | 0.846 | 89.1% | 100.0% | 0% / 100% | 均值 116.7ms（P95 112ms） |
| **向量 + 全文 RRF**（`hybrid_rrf`） | 89.1% | 85.0% | 0.926 | 97.8% | 100.0% | 0% / 100% | 均值 114.7ms（P95 131ms） |
| **RRF + 学情提权**（`rerank=off`） | **93.5%** | **90.0%** | **0.957** | **97.8%** | 83.3% | **0% / 100%** | **P95 109ms**（误拒 0%） |
| **RRF + 重排 + 提权**（`conditional`） | 89.1% | 85.0% | 0.897 | 91.3% | **100.0%** | 0% / 100% | 均值 1,525.7ms |

> 延迟与精度权衡说明：无重排的 `RRF + 学情提权` 路径已将首位命中率提升 +10.9pp（P95 仅 109ms）；开启 Cross-Encoder 重排可将跨节反例拉回 100%，但 CPU ONNX 推理开销约 1.5s，因此系统默认提供 `off / conditional / top_n / full` 可配重排策略，并在重排推理前先归还数据库连接池连接。

## 测试、评测与压测命令

在仓库根目录执行：

```powershell
# 1. Java 单元测试（认证/RBAC、心跳合并与 5 类故障恢复、Outbox Broker Confirm、按用户配额）
mvn -f backend-java/pom.xml test

# 2. Python 单元测试（切块、路由缓存、摘要中断不缓存残片、简答超时待批改、检索权限/降级、Outbox 整书幂等、跨日配额）
.\ai-service\.venv\Scripts\python.exe -m pytest ai-service/tests -v

# 3. 60 题分层 RAG 离线评测（Dev 35 / Holdout 25，输出三策略对比与 E2E 链路校验）
Set-Location ai-service
.\.venv\Scripts\python.exe -c "import json; from app.rag.evaluator import run_full_evaluation; print(json.dumps(run_full_evaluation(include_judge=False)['summary'], ensure_ascii=False, indent=2))"

# 4. 前端类型检查与生产构建
npm.cmd --prefix frontend run build

# 5. 心跳合并写三场景压测（单热点 / 多用户多小节 / 切课突发，带排空与时长漂移核对）
.\ai-service\.venv\Scripts\python.exe infra\loadtest\compare_direct_vs_coalesced.py --base-url http://localhost:8088 --requests 300 --concurrency 24
# 或使用 k6：
k6 run -e SCENARIO=hotspot infra/loadtest/heartbeat_k6.js
k6 run -e SCENARIO=multi_user infra/loadtest/heartbeat_k6.js
k6 run -e SCENARIO=lesson_switch infra/loadtest/heartbeat_k6.js
```

## 深入文档
- [知源-后端架构与源码深度导读手册.md](./docs/知源-后端架构与源码深度导读手册.md)
- [知源-企业级数据库架构设计文档-v3.0.md](./docs/知源-企业级数据库架构设计文档-v3.0.md)
- [知源-需求分析文档-v2.0.md](./docs/知源-需求分析文档-v2.0.md)
- [知源-一期概要与详细设计文档.md](./docs/知源-一期概要与详细设计文档.md)
