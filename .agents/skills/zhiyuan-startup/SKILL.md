---
name: zhiyuan-startup
description: >-
  Start, restart, or bring up the complete local Zhiyuan (知源) development stack on Windows:
  Docker Desktop + PostgreSQL/Redis/RabbitMQ containers, Java Spring Boot backend (:8088),
  Python FastAPI AI/RAG service (:8008), and Vue 3 Vite frontend (:5178).
  Use this skill whenever the user asks to 启动项目, 启动知源, 拉起本地环境, 启动服务,
  重启项目, start Zhiyuan, or preview http://localhost:5178 locally.
---

# 知源（Zhiyuan）全栈一键启动指南

按依赖顺序拉起知源本地全栈开发环境，适用于 Windows PowerShell 5.1（注意：不要使用 `&&`，统一用 `;` 分隔命令）。

## 服务与端口拓扑

| 层级 | 服务 / 目录 | 端口 | 启动顺序 |
| :--- | :--- | :--- | :--- |
| 基础设施 | `docker-compose.yml`（PostgreSQL `zhiyuan-postgres` / Redis `zhiyuan-redis` / RabbitMQ `zhiyuan-rabbitmq`） | `5433` / `6380` / `5673` (`15673`) | 第 1 步（必须先就绪） |
| 前端工作台 | `frontend/`（Vue 3 + Vite + Tailwind） | `5178` | 可与第 1 步并行 |
| Java 业务服务 | `backend-java/`（Spring Boot 3） | `8088` | 基础设施就绪后启动 |
| Python AI 服务 | `ai-service/`（FastAPI + RAG + MQ 消费者） | `8008` | 基础设施就绪后启动 |

## 标准启动步骤

### 1. 拉起 Docker 基础设施（自动兜底启动 Docker Desktop）
在项目根目录执行辅助脚本 [ensure-docker.ps1](./scripts/ensure-docker.ps1)：

```powershell
powershell -ExecutionPolicy Bypass -File .agents/skills/zhiyuan-startup/scripts/ensure-docker.ps1
```

- 若 Docker 引擎未启动，脚本会自动定位并启动 `Docker Desktop.exe`，轮询等待引擎就绪（默认超时 90 秒），随后执行 `docker compose up -d --wait`，等待三个容器健康检查全部 `healthy` 后再返回（避免 Java / FastAPI 抢跑连库失败）。
- 确认输出三个容器均为 `Running`：`zhiyuan-postgres`、`zhiyuan-redis`、`zhiyuan-rabbitmq`。
- 使用 `run_command` 调用时，建议设置 `NotificationTimeoutSeconds: 90` 以便后台自动唤醒。

### 2. 启动前端 Vite 开发服务（可与第 1 步并行）
以常驻后台进程（`IsDaemon: true`）启动：

```powershell
Set-Location frontend; npm.cmd run dev -- --host 0.0.0.0 --port 5178
```

### 3. 启动 Java 业务服务与 Python AI 服务（基础设施就绪后并行启动）
待第 1 步 `docker compose up -d` 成功返回后，以常驻后台进程（`IsDaemon: true`）并行启动以下两个服务：

```powershell
# Java Spring Boot (:8088)
Set-Location backend-java; mvn spring-boot:run
```

```powershell
# Python FastAPI (:8008)
Set-Location ai-service; .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8008
```

> 提示：如需真实调用 DeepSeek 流式问答与 AI 出题，需确保运行环境已配置 `DEEPSEEK_API_KEY`。

### 4. 启动后验证
1. **前端与 Java 联调验证**：调用 `browser` 子代理打开 `http://localhost:5178/`（Spring Boot 首次启动约需 10–15 秒，如遇短暂 500 报错等待数秒刷新重试 1–2 次），确认课程广场 3 门专栏正常加载且无控制台与网络错误。
2. **AI 服务与 MQ 验证**：通过 `manage_task`（`status`）查看 Python FastAPI 后台日志，确认出现 `RabbitMQ v2 DLX consumer connected to queue=zhiyuan.rag.sync.v2.queue` 且无异常退出。

## 常见问题排查

- **Docker API 连接失败（`dockerDesktopLinuxEngine` 找不到）**：说明 Docker Desktop 未运行，执行 [ensure-docker.ps1](./scripts/ensure-docker.ps1) 即可自动拉起并等待就绪。
- **Java 或 FastAPI 刚启动时前端报 500**：属于后端尚未完成端口监听，等待 10 秒左右刷新 `http://localhost:5178/` 即可恢复。
- **不要用 `curl` / `netstat` 轮询前端页面**：统一通过 `browser` 子代理打开 `http://localhost:5178/` 完成端到端验证。
