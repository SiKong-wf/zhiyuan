# 知源 · 课程知识库 RAG 与学情联动助手（v2.0 生产级 RAG + Java 高并发闭环）

完全独立部署的在线图文专栏学习平台 + 企业级 RAG 实时学情联动 AI 助教，与《悦动》形成「Agent 执行编排 × 生产级企业 RAG」「秒杀写削峰 × 心跳合并写」的清晰互补。

## 架构与端口规划（完全独立隔离）

| 服务 | 技术栈 | 端口 | 核心职责 |
| :--- | :--- | :--- | :--- |
| **前端工作台** | Vue 3 + TypeScript + Vite + Tailwind CSS | `5178` | 课程广场、三栏沉浸式阅读、划词问助教、检索链路透视面板、AI 随堂自测、私有笔记/错题本、RAG 评测实验室、心跳压测台 |
| **Java 业务服务** | Java 17 + Spring Boot 3 | `8088` | 课程/讲义管理、PDF/MD 多格式上传与异步入库状态机、Redis+Lua 滑动窗口限流与 Token 配额、分布式锁心跳合并写与内置压测、私有笔记与 RabbitMQ DLX 死信事件发布 |
| **AI / RAG 服务** | Python 3.11 + FastAPI | `8008` | Parent-Child 父子切片、PDF 解析、双层权限 SQL 硬过滤、双路混合检索 RRF + 学情 Boost、多轮 Query 改写与意图路由、DeepSeek SSE 流式问答、AI 随堂出题批改、18 题三策略离线评测引擎 |
| **PostgreSQL + pgvector** | Docker `pgvector/pgvector:pg16` | `5433` | 独立容器 `zhiyuan-postgres` |
| **Redis** | Docker `redis:7-alpine` | `6380` | 独立容器 `zhiyuan-redis` |
| **RabbitMQ** | Docker `rabbitmq:3-management-alpine` | `5673` / `15673` | 独立容器 `zhiyuan-rabbitmq`（含 `zhiyuan.rag.dlx` 死信拓扑） |

## 深度导读文档
- **架构与源码深度导读手册（对标《悦动》版）**：[知源-后端架构与源码深度导读手册.md](./docs/知源-后端架构与源码深度导读手册.md)
- **需求与设计文档**：[知源-需求分析文档-v2.0.md](./docs/知源-需求分析文档-v2.0.md) · [知源-一期概要与详细设计文档.md](./docs/知源-一期概要与详细设计文档.md)

## 快速启动
```powershell
# 1. 启动独立基础设施
docker compose up -d

# 2. 启动 Java Spring Boot 业务服务 (:8088)
cd backend-java
mvn spring-boot:run

# 3. 启动 Python FastAPI AI 服务 (:8008，需设置环境变量 DEEPSEEK_API_KEY)
cd ai-service
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8008

# 4. 启动 Vue 3 前端 (:5178)
cd frontend
npm.cmd run dev -- --host 0.0.0.0 --port 5178
```
打开浏览器访问：http://localhost:5178
