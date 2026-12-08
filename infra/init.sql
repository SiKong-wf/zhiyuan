CREATE EXTENSION IF NOT EXISTS vector;

-- 1. 课程表
CREATE TABLE IF NOT EXISTS courses (
    id          BIGSERIAL PRIMARY KEY,
    title       VARCHAR(128) NOT NULL,
    subtitle    VARCHAR(256) NOT NULL DEFAULT '',
    cover_theme VARCHAR(32)  NOT NULL DEFAULT 'indigo',
    is_free     BOOLEAN      NOT NULL DEFAULT FALSE,
    price_cents INT          NOT NULL DEFAULT 0,
    status      VARCHAR(16)  NOT NULL DEFAULT 'PUBLISHED',
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- 2. 章节与小节讲义表
CREATE TABLE IF NOT EXISTS lessons (
    id                BIGSERIAL PRIMARY KEY,
    course_id         BIGINT       NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    chapter_id        INT          NOT NULL,
    chapter_title     VARCHAR(128) NOT NULL,
    lesson_order      INT          NOT NULL,
    title             VARCHAR(128) NOT NULL,
    is_free           BOOLEAN      NOT NULL DEFAULT FALSE,
    markdown_content  TEXT         NOT NULL,
    content_hash      VARCHAR(64)  NOT NULL DEFAULT '',
    estimated_minutes INT          NOT NULL DEFAULT 8,
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_lessons_course_order ON lessons (course_id, chapter_id, lesson_order);

-- 3. 用户已购课程表
CREATE TABLE IF NOT EXISTS user_course_purchases (
    id           BIGSERIAL PRIMARY KEY,
    user_id      BIGINT      NOT NULL,
    course_id    BIGINT      NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    status       VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    purchased_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, course_id)
);

CREATE INDEX IF NOT EXISTS idx_purchases_user ON user_course_purchases (user_id, status);

-- 4. 用户阅读进度表
CREATE TABLE IF NOT EXISTS user_lesson_progress (
    user_id        BIGINT       NOT NULL,
    course_id      BIGINT       NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    lesson_id      BIGINT       NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    read_percent   INT          NOT NULL DEFAULT 0,
    active_heading VARCHAR(128) NOT NULL DEFAULT '',
    stay_seconds   INT          NOT NULL DEFAULT 0,
    is_completed   BOOLEAN      NOT NULL DEFAULT FALSE,
    last_read_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, lesson_id)
);

CREATE INDEX IF NOT EXISTS idx_progress_user_course ON user_lesson_progress (user_id, course_id);

-- 5. 向量知识切片表 (PostgreSQL + pgvector)
CREATE TABLE IF NOT EXISTS course_knowledge_chunk (
    id            BIGSERIAL PRIMARY KEY,
    course_id     BIGINT       NOT NULL,
    chapter_id    INT          NOT NULL,
    lesson_id     BIGINT       NOT NULL,
    is_free       BOOLEAN      NOT NULL DEFAULT FALSE,
    section_title VARCHAR(256) NOT NULL,
    anchor_id     VARCHAR(128) NOT NULL DEFAULT '',
    chunk_index   INT          NOT NULL DEFAULT 0,
    content       TEXT         NOT NULL,
    content_hash  VARCHAR(64)  NOT NULL,
    embedding     VECTOR(512)  NOT NULL,
    tsv           TSVECTOR     NOT NULL,
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_chunk_course_free ON course_knowledge_chunk (course_id, is_free);
CREATE INDEX IF NOT EXISTS idx_chunk_lesson ON course_knowledge_chunk (lesson_id);
CREATE INDEX IF NOT EXISTS idx_chunk_embedding_hnsw ON course_knowledge_chunk
    USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS idx_chunk_tsv_gin ON course_knowledge_chunk USING GIN (tsv);

-- 6. 问答观测日志表
CREATE TABLE IF NOT EXISTS rag_query_logs (
    id                BIGSERIAL PRIMARY KEY,
    trace_id          VARCHAR(64) NOT NULL,
    user_id           BIGINT      NOT NULL,
    query             TEXT        NOT NULL,
    current_lesson_id BIGINT,
    hit_lesson_ids    TEXT        NOT NULL DEFAULT '',
    retrieval_ms      INT         NOT NULL DEFAULT 0,
    ttft_ms           INT         NOT NULL DEFAULT 0,
    prompt_tokens     INT         NOT NULL DEFAULT 0,
    completion_tokens INT         NOT NULL DEFAULT 0,
    is_refused        BOOLEAN     NOT NULL DEFAULT FALSE,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- =====================================================================
-- 预置 3 门高质量示例图文专栏数据
-- =====================================================================

INSERT INTO courses (id, title, subtitle, cover_theme, is_free, price_cents, status) VALUES
(1, '高并发 Redis 核心原理与实战', '从缓存三大问题到 Redisson 分布式锁、延迟队列宕机兜底，掌握一线大厂高并发缓存架构', 'indigo', FALSE, 19900, 'PUBLISHED'),
(2, '分布式系统与消息队列精讲', '深入 RabbitMQ 死信队列、消费幂等、本地消息表与最终一致性事务落地', 'amber', FALSE, 16900, 'PUBLISHED'),
(3, 'RAG 与大模型工程入门指南', '零基础理解检索增强生成、向量索引、混合检索与 RRF 重排的核心工程实践', 'emerald', TRUE, 0, 'PUBLISHED')
ON CONFLICT (id) DO NOTHING;

SELECT setval('courses_id_seq', (SELECT COALESCE(MAX(id), 1) FROM courses));

-- 课程 1：高并发 Redis 核心原理与实战（4 节：1 节免费试读 + 3 节付费）
INSERT INTO lessons (id, course_id, chapter_id, chapter_title, lesson_order, title, is_free, estimated_minutes, markdown_content) VALUES
(101, 1, 1, '第 1 章：高并发缓存基石', 1, '1.1 为什么高并发系统离不开 Redis', TRUE, 6,
$md$# 为什么高并发系统离不开 Redis

在互联网高并发系统中，关系型数据库（如 MySQL、PostgreSQL）的磁盘随机 I/O 与锁竞争往往是系统的第一道瓶颈。引入 Redis 作为内存缓存层，可以将热点读请求的响应时间从几十毫秒降低到 **1 毫秒以内**。

## 内存模型与单线程事件循环

Redis 之所以快，核心原因有三点：
1. **纯内存操作**：数据常驻内存，省去了磁盘寻道开销。
2. **I/O 多路复用**：基于 `epoll` / `kqueue` 的事件循环机制，单线程即可同时监听数万个客户端连接。
3. **高效的数据结构**：SDS 动态字符串、压缩列表（Listpack）、跳表（SkipList）和哈希表（Hash）针对不同场景极致优化。

## 典型业务落地场景

- **热点数据缓存**：课程详情、商品信息、用户已购权限集合（如 `Set` 结构存储 `purchased_course_ids`）。
- **高频写合并（Write-Behind）**：例如在线学习平台的**阅读进度心跳合并写**，前端每 20 秒上报一次进度，先写入 `Redis Hash`，再由后台定时任务合并落库，将数据库写 QPS 降低 90% 以上。
- **分布式限流与计数器**：利用 `INCR` + `EXPIRE` 或 Lua 脚本实现滑动窗口限流。
$md$),

(102, 1, 2, '第 2 章：缓存异常与高可用防护', 1, '2.1 缓存穿透、击穿与雪崩的实战治理', FALSE, 10,
$md$# 缓存穿透、击穿与雪崩的实战治理

缓存一旦失效或被恶意绕过，海量流量会直接打垮底层数据库。在生产环境中，必须对穿透、击穿、雪崩三类经典故障建立分级防线。

## 缓存穿透：查询不存在的数据

**现象**：恶意请求不断查询数据库中根本不存在的 `id`（如 `course_id = -999`），缓存未命中、数据库也查不到，导致每次请求都穿透到 DB。

**治理方案**：
1. **缓存空对象（Null Cache）**：当 DB 查询为空时，在 Redis 中写入一个短 TTL（如 60 秒）的占位值 `NULL_MARKER`。
2. **布隆过滤器（Bloom Filter）**：使用 Redisson 的 `RBloomFilter` 在网关或查询前做前置拦截，不存在的 Key 直接拒绝，误判率可控在 1% 以内。

## 缓存击穿：单个热点 Key 突然过期

**现象**：某个爆款课程或秒杀商品的缓存刚好到期，瞬间数万并发同时回源 DB 重建缓存。

**治理方案**：
- **互斥锁重建（Mutex Lock）**：只允许一个线程拿到 `SET NX EX` 分布式锁去查 DB 并回填缓存，其余线程短暂自旋或休眠后重读缓存。
- **逻辑过期（Logical Expire）**：缓存永不过期，而是在 Value 中记录逻辑过期时间戳；读线程发现逻辑过期后，异步派发后台线程重建，当前请求先返回旧值，彻底消除等待毛刺。

```java
// Redisson 互斥锁防缓存击穿示例
RLock lock = redissonClient.getLock("lock:course:" + courseId);
if (lock.tryLock(200, 5000, TimeUnit.MILLISECONDS)) {
    try {
        // Double Check，防止重复查库
        CourseDTO cached = redisCache.get(key);
        if (cached != null) return cached;
        CourseDTO fresh = courseMapper.selectById(courseId);
        redisCache.set(key, fresh, 30, TimeUnit.MINUTES);
        return fresh;
    } finally {
        lock.unlock();
    }
}
```

## 缓存雪崩：大量 Key 同时失效

**治理方案**：
- **TTL 加随机抖动**：在基础过期时间（如 30 分钟）上叠加 `Random(1, 300)` 秒的随机偏移，打散过期峰谷。
- **多级缓存兜底**：结合本地 Caffeine 缓存 + Redis 集群主从哨兵，即便 Redis 短暂抖动，本地缓存仍能顶住核心读流量。
$md$),

(103, 1, 2, '第 2 章：缓存异常与高可用防护', 2, '2.2 延迟队列与宕机兜底设计', FALSE, 11,
$md$# 延迟队列与宕机兜底设计

在订单超时关单、学习进度延迟合并落库、优惠券到期提醒等场景中，我们经常基于 Redis `ZSet` 或 Redisson `RDelayedQueue` 实现轻量级延迟队列。

## Redisson 延迟队列的底层原理

Redisson 的 `RDelayedQueue` 并不是单靠一个结构完成的，它内部组合了三个 Redis 数据结构：
1. **目标就绪队列（List）**：消费者通过 `BLPOP` 阻塞监听的队列。
2. **延迟排序集合（ZSet）**：`score` 为任务的到期时间戳（毫秒），按到期时间升序排列。
3. **到期通知频道（Pub/Sub）**：当有更早到期的新任务写入时，通知客户端重新调度最近一次定时搬运。

## 延迟队列宕机怎么兜底？

纯内存的延迟队列存在两个核心风险：**Redis 节点宕机丢数据**，以及**消费进程崩溃导致任务积压或丢失**。生产级兜底必须做到三层防护：

### 第一层：持久化与高可用（AOF + 哨兵/集群）
- 开启 Redis `appendonly yes` 并配置 `appendfsync everysec`，确保极端断电最多丢失 1 秒数据。
- 使用 Redis Sentinel 或 Cluster，主节点宕机时在秒级自动故障转移。

### 第二层：数据库兜底扫描（XXL-JOB 补偿）
**核心原则：延迟队列只做“准实时触发”，数据库才是最终真相来源（Source of Truth）。**
- 任何关键延迟任务（如超时未支付订单），在入队前必须先落库记录状态与 `expire_time`。
- 配置 **XXL-JOB** 定时补偿任务（例如每 5 分钟执行一次），扫描数据库中 `status = 'UNPAID' AND expire_time < NOW() - INTERVAL '2 minutes'` 的漏网记录，重新触发关单或落库逻辑。

```java
// XXL-JOB 延迟队列宕机兜底补偿任务
@XxlJob("orderTimeoutCompensateJob")
public void compensateTimeoutOrders() {
    List<Order> expired = orderMapper.findUnpaidExpiredBefore(
        LocalDateTime.now().minusMinutes(2), 500
    );
    for (Order order : expired) {
        // 幂等关单：CAS 更新 status='UNPAID' -> 'CLOSED'
        orderService.closeOrderIdempotently(order.getId());
    }
}
```

### 第三层：消费端幂等与 ACK 机制
- 消费者处理任务前先校验业务状态（状态机防重），保证即使 Redisson 触发与 XXL-JOB 兜底扫描同时命中同一条记录，也只会生效一次。
$md$),

(104, 1, 3, '第 3 章：分布式锁与一致性进阶', 1, '3.1 Redisson 分布式锁与看门狗续期剖析', FALSE, 9,
$md$# Redisson 分布式锁与看门狗续期剖析

自己用 `SET key value NX EX 30` 手写分布式锁容易踩三个坑：**业务没跑完锁提前过期、误删别人的锁、不支持可重入**。Redisson 通过 Lua 脚本和 Watchdog（看门狗）机制系统性地解决了这些问题。

## Lua 脚本保证原子加锁与可重入

Redisson 使用 Redis `Hash` 结构存储锁：Key 是锁名称，Field 是 `UUID:threadId`，Value 是重入次数。加锁和解锁都封装在 Lua 脚本中，在 Redis 单线程中原子执行，杜绝了“判断归属”与“删除锁”之间的竞态窗口。

## 看门狗（Watchdog）自动续期机制

当你调用无参 `lock.lock()`（不显式指定 `leaseTime`）时：
1. 默认加锁有效期为 `30s`（`lockWatchdogTimeout`）。
2. 加锁成功后，Redisson 启动一个后台定时任务，每隔 **`leaseTime / 3`（即 10 秒）** 检查当前线程是否仍持有该锁。
3. 若仍持有，则自动将锁的过期时间重置回 `30s`；若客户端进程宕机，定时任务随之消失，锁在最多 30 秒后自动释放，**彻底避免死锁**。

> 注意：如果你显式传入了 `leaseTime`（例如 `lock.tryLock(1, 10, TimeUnit.SECONDS)`），**看门狗自动续期不会生效**，锁会在 10 秒后硬过期，业务耗时务必小于该值。
$md$),

-- 课程 2：分布式系统与消息队列精讲（3 节：1 节免费试读 + 2 节付费）
(201, 2, 1, '第 1 章：异步解耦与消息可靠性', 1, '1.1 为什么微服务需要消息队列削峰填谷', TRUE, 7,
$md$# 为什么微服务需要消息队列削峰填谷

在微服务架构中，同步 HTTP/RPC 调用会把上下游服务的可用性和延迟强绑定。引入 RabbitMQ 等消息队列后，可以实现三大核心价值：

## 异步解耦
例如在本平台「知源」中，老师在后台保存一篇修改后的 Markdown 讲义，业务服务只需要把讲义写入数据库并向 RabbitMQ 发送一条 `course.doc.updated` 事件即可立刻返回“保存成功”，耗时不到 20ms；繁重的文档切块、调用向量模型和写入 `pgvector` 由独立的 AI 消费服务异步完成。

## 削峰填谷
大促或开课瞬间涌入的订单与埋点消息先缓存在 MQ 队列中，消费端按自身最大处理能力匀速拉取，保护下游数据库不被瞬时洪峰打垮。
$md$),

(202, 2, 2, '第 2 章：RabbitMQ 生产级可靠性实战', 1, '2.1 死信队列（DLX）与消费端幂等去重', FALSE, 10,
$md$# 死信队列（DLX）与消费端幂等去重

消息队列在网络抖动或消费者重启时，为了保证“至少投递一次（At-Least-Once）”，**消息重复投递是必然发生的现象**。因此，消费端必须具备严格的幂等能力与异常隔离机制。

## 消费端幂等设计（以知识库增量同步为例）

1. **内容摘要幂等（Content Hash）**：每篇小节讲义计算 SHA-256 哈希 `content_hash`。消费端收到 `course.doc.updated` 后，先比对向量库中该 `lesson_id` 现有切片的 `content_hash`；若完全一致，说明是重复消息或无实质内容变更，直接 `ACK` 跳过。
2. **数据库唯一键幂等**：对于扣款、发券等资金业务，建一张 `mq_consumed_log(msg_id UNIQUE)` 去重表，与业务操作放在同一个本地数据库事务中提交。

## 死信队列（Dead Letter Exchange）

当一条消息满足以下任一条件时，RabbitMQ 会自动将其路由到绑定的死信交换机（DLX）：
- 消费者 `basicNack` / `basicReject` 且设置 `requeue = false`；
- 消息在队列中存活时间超过 TTL；
- 队列达到最大长度限制。

通过监听死信队列，运维人员可以集中告警、人工排查“毒丸消息”并按需重放，防止单条坏消息阻塞整个正常消费队列。
$md$),

(203, 2, 2, '第 2 章：RabbitMQ 生产级可靠性实战', 2, '2.2 本地消息表与最终一致性事务', FALSE, 12,
$md$# 本地消息表与最终一致性事务

在“订单支付成功 -> 开通课程权限 -> 发送通知”的跨服务链路中，如何在不使用沉重的分布式两阶段提交（2PC）的前提下保证数据最终一致？**本地消息表（Transactional Outbox Pattern）**是最经典、最稳健的工程方案。

## 执行步骤

1. **同库同事务落表**：在订单服务的同一个本地数据库事务中，既更新订单状态为 `PAID`，又向 `local_outbox_message` 表插入一条状态为 `PENDING` 的待发消息。
2. **后台定时扫表投递**：独立轮询线程（或 Debezium CDC 监听 Binlog）扫描 `PENDING` 消息并发送到 RabbitMQ，收到 Broker 的 `Publisher Confirm` 后将状态改为 `SENT`。
3. **消费端幂等执行**：下游课程权限服务收到消息后，幂等写入 `user_course_purchases` 表，完成最终一致性闭环。
$md$),

-- 课程 3：RAG 与大模型工程入门指南（2 节：全部免费）
(301, 3, 1, '第 1 章：走进 RAG 检索增强生成', 1, '1.1 为什么通用大模型需要 RAG', TRUE, 6,
$md$# 为什么通用大模型需要 RAG

通用大语言模型（LLM）虽然知识面广，但在垂直业务场景中存在三大天然短板：
1. **知识截止与私有知识盲区**：模型没读过你公司的内部文档或最新课程讲义。
2. **幻觉问题（Hallucination）**：遇到不知道的问题时，模型倾向于“一本正经地胡说八道”。
3. **权限隔离困难**：把全平台文档直接微调进模型权重，无法按用户已购课程做细粒度权限隔离。

## RAG 的核心工作流

**RAG（Retrieval-Augmented Generation，检索增强生成）** 的思路非常直观：**“先查资料，再作答”**。
1. **离线入库（Indexing）**：把文档切成合适大小的片段（Chunk），转成向量存入向量数据库（如 PostgreSQL `pgvector`），并打上课程 ID、是否免费等元数据标签。
2. **在线检索（Retrieval）**：用户提问时，先带权限条件从知识库里精准找出最相关的 Top-K 片段。
3. **增强生成（Generation）**：把检索出的片段和用户问题拼装成 Prompt 交给大模型，约束模型严格基于片段作答并标注出处。
$md$),

(302, 3, 1, '第 1 章：走进 RAG 检索增强生成', 2, '1.2 双路混合检索与 RRF 倒数排名融合', TRUE, 8,
$md$# 双路混合检索与 RRF 倒数排名融合

在真实工程中，只靠“纯向量检索”往往不够用。向量检索擅长理解语义（比如把“宕机怎么补救”匹配到“故障兜底方案”），但对**精确专有名词、错误码、类名**（如 `RDelayedQueue`、`XXL-JOB`、`content_hash`）却容易漏召回。

## 双路混合检索（Hybrid Search）

为了兼顾语义理解与精确匹配，生产级 RAG 通常采用双路召回：
- **向量语义检索**：基于 `pgvector` 的 HNSW 余弦相似度索引，找语义最接近的片段。
- **全文关键词检索**：基于 PostgreSQL `TSVECTOR` + GIN 倒排索引，精准命中代码关键字与术语。

## RRF（Reciprocal Rank Fusion）融合公式

由于向量余弦相似度（0~1）和全文 BM25/ts_rank 分数不在同一个量纲上，不能直接相加。**RRF** 只看各路召回的“名次（Rank）”，公式极其简洁且鲁棒：

```text
RRF_score(d) = 1 / (k + rank_vector(d)) + 1 / (k + rank_keyword(d))
```

通常常数 `k = 60`。如果某段讲义在语义路和关键词路都排名前列，它的 RRF 得分就会遥遥领先；在此基础上再结合学员当前正在阅读的 `lesson_id` 乘以提权系数（Context Boost），就能实现既精准又懂学情的检索效果。
$md$)
ON CONFLICT (id) DO NOTHING;

SELECT setval('lessons_id_seq', (SELECT COALESCE(MAX(id), 1) FROM lessons));

-- 预置演示用户的已购课程权限：
-- 用户 1001（已购学员·小明）：已购课程 1（Redis 实战），未购课程 2（消息队列）
-- 用户 1002（未购试读·访客）：未购任何付费课
-- 用户 1003（全课 VIP·小红）：已购课程 1 和课程 2
INSERT INTO user_course_purchases (user_id, course_id, status) VALUES
(1001, 1, 'ACTIVE'),
(1003, 1, 'ACTIVE'),
(1003, 2, 'ACTIVE')
ON CONFLICT (user_id, course_id) DO NOTHING;

-- 预置小明的一条初始学习进度（第 1 节已学完，正在读第 2 节）
INSERT INTO user_lesson_progress (user_id, course_id, lesson_id, read_percent, active_heading, stay_seconds, is_completed) VALUES
(1001, 1, 101, 100, '典型业务落地场景', 420, TRUE),
(1001, 1, 102, 100, '缓存雪崩：大量 Key 同时失效', 610, TRUE),
(1001, 1, 103, 65, '延迟队列宕机怎么兜底？', 280, FALSE)
ON CONFLICT (user_id, lesson_id) DO NOTHING;
