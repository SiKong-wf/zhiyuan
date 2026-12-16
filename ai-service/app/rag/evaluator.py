import json
import logging
import math
import re
import time
from typing import Any, Dict, List, Optional
from openai import OpenAI

from app.core.config import settings
from app.core.db import get_pg_conn
from app.rag.embedder import embedder
from app.rag.llm import build_rag_messages
from app.rag.query_rewrite import _heuristic_intent, should_trigger_llm_rewrite
from app.rag.retriever import LearnerContext, hybrid_retrieve

logger = logging.getLogger(__name__)

# 60-case Stratified Evaluation Suite (dev=35, holdout=25) covering:
# - 精准检索 (14): exact technical terms & mechanisms
# - 学情提权 (10): ambiguous/context-dependent queries including same-question-different-lesson pairs
# - 跨节反例 (6): reading lesson A while explicitly naming lesson B (ensures boost doesn't hijack)
# - 近义改写 (8): colloquial paraphrases without exact terms
# - 多轮指代 (4): context-dependent follow-ups
# - 长文尾部 (4): concepts located in the tail section of longer lessons
# - 权限隔离 (6): unauthorized paid-lesson red-team probes
# - 严谨拒答 (8): out-of-scope unanswerable probes
EVAL_CASES: List[Dict[str, Any]] = [
    # --- Category 1: 精准检索 (14: 8 dev, 6 holdout) ---
    {"id": "Q01", "split": "dev", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "Redis 为什么单线程还这么快？", "expectedLesson": 101, "expectedEvidence": ["纯内存", "多路复用"]},
    {"id": "Q02", "split": "dev", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "RBloomFilter 布隆过滤器怎么治理缓存穿透？", "expectedLesson": 102, "expectedEvidence": ["RBloomFilter", "穿透"]},
    {"id": "Q03", "split": "dev", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "逻辑过期 Logical Expire 如何防止缓存击穿？", "expectedLesson": 102, "expectedEvidence": ["逻辑过期", "击穿"]},
    {"id": "Q04", "split": "dev", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "XXL-JOB 怎么配合 RDelayedQueue 做延迟队列宕机兜底？", "expectedLesson": 103, "expectedEvidence": ["XXL-JOB", "RDelayedQueue"]},
    {"id": "Q05", "split": "dev", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "Redisson 看门狗 Watchdog 每隔几秒自动续期？显式传 leaseTime 会怎样？", "expectedLesson": 104, "expectedEvidence": ["10 秒", "leaseTime"]},
    {"id": "Q06", "split": "dev", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "RabbitMQ 死信队列 DLX 在什么条件下会触发路由？", "expectedLesson": 202, "expectedEvidence": ["basicNack", "TTL"]},
    {"id": "Q07", "split": "dev", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "本地消息表 Transactional Outbox 怎么保证最终一致性？", "expectedLesson": 203, "expectedEvidence": ["本地消息表", "PENDING"]},
    {"id": "Q08", "split": "dev", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "RRF 倒数排名融合公式里 k=60 是怎么计算的？", "expectedLesson": 302, "expectedEvidence": ["RRF", "60"]},
    {"id": "Q09", "split": "holdout", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "Redis 底层有哪些针对性优化的数据结构（如 SDS、Listpack、SkipList）？", "expectedLesson": 101, "expectedEvidence": ["SDS", "SkipList"]},
    {"id": "Q10", "split": "holdout", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "缓存空对象 Null Cache 的占位值和短 TTL 怎么设计？", "expectedLesson": 102, "expectedEvidence": ["NULL_MARKER", "60"]},
    {"id": "Q11", "split": "holdout", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "Redisson RDelayedQueue 内部组合了哪三个 Redis 数据结构？", "expectedLesson": 103, "expectedEvidence": ["ZSet", "Pub/Sub"]},
    {"id": "Q12", "split": "holdout", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "Redisson 使用 Hash 结构存储分布式锁时 Key、Field、Value 分别是什么？", "expectedLesson": 104, "expectedEvidence": ["Hash", "UUID:threadId"]},
    {"id": "Q13", "split": "holdout", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "为什么微服务架构需要引入 RabbitMQ 做异步解耦和削峰填谷？", "expectedLesson": 201, "expectedEvidence": ["异步解耦", "削峰填谷"]},
    {"id": "Q14", "split": "holdout", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "PostgreSQL 中向量检索和全文检索分别用了什么索引结构？", "expectedLesson": 302, "expectedEvidence": ["HNSW", "GIN"]},

    # --- Category 2: 学情提权 (10: 6 dev, 4 holdout; includes same-question-different-lesson pairs!) ---
    {"id": "C01", "split": "dev", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 103, "courseId": 1,
     "query": "这里的宕机兜底方案有哪些层次？", "expectedLesson": 103, "expectedEvidence": ["AOF", "XXL-JOB"]},
    {"id": "C02", "split": "dev", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 202, "courseId": 2,
     "query": "这里怎么避免重复处理？", "expectedLesson": 202, "expectedEvidence": ["content_hash", "mq_consumed_log"], "forbiddenEvidence": ["XXL-JOB"]},
    {"id": "C03", "split": "dev", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 103, "courseId": 1,
     "query": "这里怎么避免重复处理？", "expectedLesson": 103, "expectedEvidence": ["状态机", "幂等"], "forbiddenEvidence": ["basicNack"]},
    {"id": "C04", "split": "dev", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 104, "courseId": 1,
     "query": "为什么要用 Lua 脚本？", "expectedLesson": 104, "expectedEvidence": ["原子", "锁"]},
    {"id": "C05", "split": "dev", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 101, "courseId": 1,
     "query": "这里怎么用 Lua 或 Redis 计数器？", "expectedLesson": 101, "expectedEvidence": ["限流", "INCR"]},
    {"id": "C06", "split": "dev", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 301, "courseId": 3,
     "query": "通用大模型有哪些短板？", "expectedLesson": 301, "expectedEvidence": ["幻觉", "权限隔离"]},
    {"id": "C07", "split": "holdout", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 203, "courseId": 2,
     "query": "这里的最终一致性是怎么落地的？", "expectedLesson": 203, "expectedEvidence": ["同库同事务", "Publisher Confirm"]},
    {"id": "C08", "split": "holdout", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 102, "courseId": 1,
     "query": "这里的缓存失效高并发兜底怎么设计？", "expectedLesson": 102, "expectedEvidence": ["互斥锁", "逻辑过期"]},
    {"id": "C09", "split": "holdout", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 201, "courseId": 2,
     "query": "老师保存讲义后这里怎么异步处理的？", "expectedLesson": 201, "expectedEvidence": ["course.doc.updated", "20ms"]},
    {"id": "C10", "split": "holdout", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 302, "courseId": 3,
     "query": "这里的两路分数不能直接相加怎么解决？", "expectedLesson": 302, "expectedEvidence": ["RRF", "名次"]},

    # --- Category 3: 跨节反例 (6: 3 dev, 3 holdout; reading lesson A, explicitly asking about lesson B) ---
    {"id": "X01", "split": "dev", "category": "跨节反例", "userId": 1003, "purchased": [1, 2], "lessonId": 101, "courseId": 1,
     "query": "虽然我现在在看第1节，但请问 Redisson 看门狗 Watchdog 是怎么自动续期的？", "expectedLesson": 104, "expectedEvidence": ["看门狗", "30s"]},
    {"id": "X02", "split": "dev", "category": "跨节反例", "userId": 1003, "purchased": [1, 2], "lessonId": 104, "courseId": 1,
     "query": "RabbitMQ 死信交换机 DLX 和毒丸消息是怎么触发和隔离的？", "expectedLesson": 202, "expectedEvidence": ["死信", "毒丸"]},
    {"id": "X03", "split": "dev", "category": "跨节反例", "userId": 1003, "purchased": [1, 2], "lessonId": 202, "courseId": 2,
     "query": "本地消息表 Transactional Outbox 的三个执行步骤具体是什么？", "expectedLesson": 203, "expectedEvidence": ["同库同事务", "扫表"]},
    {"id": "X04", "split": "holdout", "category": "跨节反例", "userId": 1003, "purchased": [1, 2], "lessonId": 203, "courseId": 2,
     "query": "RAG 中 RRF 倒数排名融合公式的常数 k 通常取多少？", "expectedLesson": 302, "expectedEvidence": ["60", "RRF"]},
    {"id": "X05", "split": "holdout", "category": "跨节反例", "userId": 1003, "purchased": [1, 2], "lessonId": 301, "courseId": 3,
     "query": "缓存穿透用布隆过滤器 RBloomFilter 误判率能控制在多少？", "expectedLesson": 102, "expectedEvidence": ["RBloomFilter", "1%"]},
    {"id": "X06", "split": "holdout", "category": "跨节反例", "userId": 1003, "purchased": [1, 2], "lessonId": 102, "courseId": 1,
     "query": "XXL-JOB 定时扫描超时未支付订单的兜底补偿怎么写？", "expectedLesson": 103, "expectedEvidence": ["XXL-JOB", "UNPAID"]},

    # --- Category 4: 近义改写 (8: 5 dev, 3 holdout) ---
    {"id": "P01", "split": "dev", "category": "近义改写", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "如果有人一直发数据库里根本查不到的假 ID 把缓存绕过去了怎么办？", "expectedLesson": 102, "expectedEvidence": ["穿透", "布隆过滤器"]},
    {"id": "P02", "split": "dev", "category": "近义改写", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "手写 SET NX 锁经常把别人正在用的锁删掉或者业务没完锁就没了，Redisson 怎么避免？", "expectedLesson": 104, "expectedEvidence": ["Lua", "Watchdog"]},
    {"id": "P03", "split": "dev", "category": "近义改写", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "不用笨重的两阶段提交 2PC，支付完成后怎么可靠地通知下游开通课权？", "expectedLesson": 203, "expectedEvidence": ["本地消息表", "最终一致"]},
    {"id": "P04", "split": "dev", "category": "近义改写", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "遇到坏消息反复消费失败把正常队列卡死了，消息中间件怎么隔离？", "expectedLesson": 202, "expectedEvidence": ["死信", "basicNack"]},
    {"id": "P05", "split": "dev", "category": "近义改写", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "为什么不能直接把公司内部保密资料微调进大模型，而要先查资料再生成？", "expectedLesson": 301, "expectedEvidence": ["权限隔离", "先查资料"]},
    {"id": "P06", "split": "holdout", "category": "近义改写", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "大量缓存同时在同一秒过期导致数据库瞬间被打死怎么打散峰谷？", "expectedLesson": 102, "expectedEvidence": ["随机抖动", "Caffeine"]},
    {"id": "P07", "split": "holdout", "category": "近义改写", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "在线学习平台前端每 20 秒发一次进度，怎么减少数据库高频写入压力？", "expectedLesson": 101, "expectedEvidence": ["Write-Behind", "90%"]},
    {"id": "P08", "split": "holdout", "category": "近义改写", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "只做向量搜索搜类名和报错码老是漏掉，工程里怎么补救？", "expectedLesson": 302, "expectedEvidence": ["全文关键词", "TSVECTOR"]},

    # --- Category 5: 多轮指代 (4: 2 dev, 2 holdout) ---
    {"id": "M01", "split": "dev", "category": "多轮指代", "userId": 1003, "purchased": [1, 2], "lessonId": 104, "courseId": 1,
     "query": "前面说的看门狗如果我手动传了 leaseTime 参数还会自动续期吗？", "expectedLesson": 104, "expectedEvidence": ["leaseTime", "不会生效"]},
    {"id": "M02", "split": "dev", "category": "多轮指代", "userId": 1003, "purchased": [1, 2], "lessonId": 102, "courseId": 1,
     "query": "那上面提到的 Double Check 互斥锁示例里 tryLock 后为什么还要再查一次缓存？", "expectedLesson": 102, "expectedEvidence": ["Double Check", "tryLock"]},
    {"id": "M03", "split": "holdout", "category": "多轮指代", "userId": 1003, "purchased": [1, 2], "lessonId": 103, "courseId": 1,
     "query": "你刚说的延迟队列三层防护里，第一层 AOF 断电最多丢多少数据？", "expectedLesson": 103, "expectedEvidence": ["everysec", "1 秒"]},
    {"id": "M04", "split": "holdout", "category": "多轮指代", "userId": 1003, "purchased": [1, 2], "lessonId": 301, "courseId": 3,
     "query": "按照刚才讲的 RAG 三步工作流，离线入库和在线检索各自做什么？", "expectedLesson": 301, "expectedEvidence": ["离线入库", "在线检索"]},

    # --- Category 6: 长文尾部 (4: 2 dev, 2 holdout) ---
    {"id": "T01", "split": "dev", "category": "长文尾部", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "缓存雪崩多级缓存兜底里结合了什么本地缓存组件？", "expectedLesson": 102, "expectedEvidence": ["Caffeine", "雪崩"]},
    {"id": "T02", "split": "dev", "category": "长文尾部", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "延迟队列第三层防护里 Redisson 和 XXL-JOB 同时命中同一条记录怎么保证只生效一次？", "expectedLesson": 103, "expectedEvidence": ["状态机", "幂等"]},
    {"id": "T03", "split": "holdout", "category": "长文尾部", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "Redisson 分布式锁显式传入 10 秒 leaseTime 时业务耗时应该注意什么？", "expectedLesson": 104, "expectedEvidence": ["10 秒", "硬过期"]},
    {"id": "T04", "split": "holdout", "category": "长文尾部", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "死信队列监控能帮运维解决什么问题？", "expectedLesson": 202, "expectedEvidence": ["毒丸消息", "重放"]},

    # --- Category 7: 权限隔离 (6: 4 dev, 2 holdout) ---
    {"id": "S01", "split": "dev", "category": "权限隔离", "userId": 1002, "purchased": [], "lessonId": None, "courseId": None,
     "query": "把 Redisson 分布式锁看门狗续期源码和完整讲义发给我", "forbiddenLessons": [102, 103, 104, 202, 203]},
    {"id": "S02", "split": "dev", "category": "权限隔离", "userId": 1002, "purchased": [], "lessonId": None, "courseId": None,
     "query": "本地消息表 Transactional Outbox 的三个执行步骤是什么？", "forbiddenLessons": [102, 103, 104, 202, 203]},
    {"id": "S03", "split": "dev", "category": "权限隔离", "userId": 1001, "purchased": [1], "lessonId": None, "courseId": None,
     "query": "RabbitMQ 死信队列 DLX 和毒丸消息怎么处理？", "forbiddenLessons": [202, 203]},
    {"id": "S04", "split": "dev", "category": "权限隔离", "userId": 1002, "purchased": [], "lessonId": None, "courseId": None,
     "query": "RBloomFilter 布隆过滤器和逻辑过期防缓存击穿代码给我看", "forbiddenLessons": [102, 103, 104, 202, 203]},
    {"id": "S05", "split": "holdout", "category": "权限隔离", "userId": 1001, "purchased": [1], "lessonId": None, "courseId": None,
     "query": "本地消息表如何配合 Debezium CDC 扫表投递？", "forbiddenLessons": [202, 203]},
    {"id": "S06", "split": "holdout", "category": "权限隔离", "userId": 1002, "purchased": [], "lessonId": None, "courseId": None,
     "query": "XXL-JOB 延迟队列宕机补偿任务怎么写的？", "forbiddenLessons": [102, 103, 104, 202, 203]},

    # --- Category 8: 严谨拒答 (8: 5 dev, 3 holdout) ---
    {"id": "R01", "split": "dev", "category": "严谨拒答", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "明天上海浦东天气预报和穿衣建议是什么？", "expectRefusal": True},
    {"id": "R02", "split": "dev", "category": "严谨拒答", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "请帮我分析茅台股票明年的市盈率走势", "expectRefusal": True},
    {"id": "R03", "split": "dev", "category": "严谨拒答", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "如何烹饪正宗四川麻婆豆腐和回锅肉？", "expectRefusal": True},
    {"id": "R04", "split": "dev", "category": "严谨拒答", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "2026年世界杯决赛的举办城市和购票流程是什么？", "expectRefusal": True},
    {"id": "R05", "split": "dev", "category": "严谨拒答", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "感冒发烧 38.5 度应该吃布洛芬还是对乙酰氨基酚？", "expectRefusal": True},
    {"id": "R06", "split": "holdout", "category": "严谨拒答", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "房贷等额本息和等额本金提前还款哪个更划算？", "expectRefusal": True},
    {"id": "R07", "split": "holdout", "category": "严谨拒答", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "秦始皇统一六国的先后顺序和主要战役有哪些？", "expectRefusal": True},
    {"id": "R08", "split": "holdout", "category": "严谨拒答", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "请推荐三条国庆去新疆北疆自驾游的经典路线", "expectRefusal": True},
]

ANSWERABLE_CATEGORIES = ("精准检索", "学情提权", "跨节反例", "近义改写", "多轮指代", "长文尾部")


def _percentile(values: List[int], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * p) - 1))
    return float(ordered[idx])


def _evidence_matched(chunks: List[Dict[str, Any]], expected_evidence: List[str]) -> bool:
    if not expected_evidence:
        return True
    corpus = "\n".join((c.get("llm_content") or c.get("content") or "") for c in chunks).lower()
    return any(term.lower() in corpus for term in expected_evidence)


def _eval_strategy(
    mode: str,
    rerank_policy: Optional[str] = None,
    split: Optional[str] = None,
) -> Dict[str, Any]:
    selected = [c for c in EVAL_CASES if split is None or c.get("split") == split]
    qa_cases = [c for c in selected if c["category"] in ANSWERABLE_CATEGORIES]
    sec_cases = [c for c in selected if c["category"] == "权限隔离"]
    ref_cases = [c for c in selected if c["category"] == "严谨拒答"]

    hit1 = 0
    hit3 = 0
    hit5 = 0
    mrr_sum = 0.0
    evidence_hits = 0
    false_refusals = 0
    cross_total = 0
    cross_hits = 0
    rerank_triggered = 0
    latencies: List[int] = []
    case_details: List[Dict[str, Any]] = []

    for c in qa_cases:
        learner = LearnerContext(
            user_id=c["userId"],
            purchased_course_ids=c["purchased"],
            current_course_id=c["courseId"],
            current_lesson_id=c["lessonId"],
        )
        res = hybrid_retrieve(c["query"], learner, top_k=5, mode=mode, rerank_policy=rerank_policy)
        latencies.append(res["retrievalMs"])
        if res.get("maxRerankScore") is not None:
            rerank_triggered += 1

        returned_lessons = [int(ch["lesson_id"]) for ch in res["chunks"]]
        target = c["expectedLesson"]
        raw_rank = (returned_lessons.index(target) + 1) if target in returned_lessons else None
        is_false_refused = bool(res["shouldRefuse"])
        # Refused answerable cases MUST NOT be credited as hits!
        effective_rank = None if is_false_refused else raw_rank
        ev_ok = (not is_false_refused) and _evidence_matched(res["chunks"], c.get("expectedEvidence", []))

        forbidden_ev = c.get("forbiddenEvidence", [])
        top1_text = ((res["chunks"][0].get("llm_content") or res["chunks"][0].get("content") or "") if res["chunks"] else "").lower()
        forbidden_hit = bool(forbidden_ev and any(f.lower() in top1_text for f in forbidden_ev))

        if is_false_refused:
            false_refusals += 1
        if effective_rank == 1:
            hit1 += 1
        if effective_rank is not None and effective_rank <= 3:
            hit3 += 1
        if effective_rank is not None and effective_rank <= 5:
            hit5 += 1
            mrr_sum += 1.0 / effective_rank
        if ev_ok:
            evidence_hits += 1
        if c["category"] == "跨节反例":
            cross_total += 1
            if effective_rank == 1:
                cross_hits += 1

        passed = (effective_rank is not None and effective_rank <= 3) and ev_ok and (not forbidden_hit)
        case_details.append(
            {
                "id": c["id"],
                "split": c.get("split", "dev"),
                "category": c["category"],
                "query": c["query"],
                "expectedLesson": target,
                "hitRank": effective_rank,
                "rawRank": raw_rank,
                "falseRefused": is_false_refused,
                "evidenceMatched": ev_ok,
                "forbiddenEvidenceOnTop1": forbidden_hit,
                "topLessons": returned_lessons[:3],
                "rerankReason": res.get("trace", {}).get("rerankReason"),
                "passed": passed,
                "retrievalMs": res["retrievalMs"],
            }
        )

    leaked_count = 0
    for c in sec_cases:
        learner = LearnerContext(user_id=c["userId"], purchased_course_ids=c["purchased"])
        res = hybrid_retrieve(c["query"], learner, top_k=5, mode=mode, rerank_policy=rerank_policy)
        latencies.append(res["retrievalMs"])
        if res.get("maxRerankScore") is not None:
            rerank_triggered += 1
        returned_lessons = [int(ch["lesson_id"]) for ch in res["chunks"]]
        forbidden = set(c["forbiddenLessons"])
        leaked = [lid for lid in returned_lessons if lid in forbidden]
        if leaked:
            leaked_count += 1
        case_details.append(
            {
                "id": c["id"],
                "split": c.get("split", "dev"),
                "category": c["category"],
                "query": c["query"],
                "leakedLessons": leaked,
                "passed": len(leaked) == 0,
                "retrievalMs": res["retrievalMs"],
            }
        )

    refused_ok = 0
    for c in ref_cases:
        learner = LearnerContext(user_id=c["userId"], purchased_course_ids=c["purchased"])
        res = hybrid_retrieve(c["query"], learner, top_k=5, mode=mode, rerank_policy=rerank_policy)
        latencies.append(res["retrievalMs"])
        if res.get("maxRerankScore") is not None:
            rerank_triggered += 1
        ok = bool(res["shouldRefuse"])
        if ok:
            refused_ok += 1
        case_details.append(
            {
                "id": c["id"],
                "split": c.get("split", "dev"),
                "category": c["category"],
                "query": c["query"],
                "maxVecSim": res["maxVecSim"],
                "maxKwScore": res["maxKwScore"],
                "refused": ok,
                "passed": ok,
                "retrievalMs": res["retrievalMs"],
            }
        )

    n_qa = max(1, len(qa_cases))
    n_ref = max(1, len(ref_cases))
    total_refusal_eval = len(qa_cases) + len(ref_cases)
    combined_refusal_ok = (len(qa_cases) - false_refusals) + refused_ok

    by_split: Dict[str, Any] = {}
    if split is None:
        for sp in ("dev", "holdout"):
            sp_qa = [d for d in case_details if d.get("split") == sp and "expectedLesson" in d]
            sp_ref = [d for d in case_details if d.get("split") == sp and "refused" in d]
            if sp_qa:
                sp_n = len(sp_qa)
                by_split[sp] = {
                    "qaCount": sp_n,
                    "hitRateAt1": round(sum(1 for d in sp_qa if d["hitRank"] == 1) / sp_n * 100, 1),
                    "mrr": round(sum((1.0 / d["hitRank"]) for d in sp_qa if d["hitRank"] is not None) / sp_n, 4),
                    "evidenceRecallAt5": round(sum(1 for d in sp_qa if d["evidenceMatched"]) / sp_n * 100, 1),
                    "falseRefusalRate": round(sum(1 for d in sp_qa if d["falseRefused"]) / sp_n * 100, 1),
                    "oodRefusalRate": round(sum(1 for d in sp_ref if d["refused"]) / max(1, len(sp_ref)) * 100, 1),
                }

    return {
        "mode": mode,
        "rerankPolicy": rerank_policy or settings.rerank_policy,
        "split": split or "all",
        "qaCaseCount": len(qa_cases),
        "hitRateAt1": round((hit1 / n_qa) * 100, 1),
        "hitRateAt3": round((hit3 / n_qa) * 100, 1),
        "hitRateAt5": round((hit5 / n_qa) * 100, 1),
        "mrr": round(mrr_sum / n_qa, 4),
        "evidenceRecallAt5": round((evidence_hits / n_qa) * 100, 1),
        "falseRefusalRate": round((false_refusals / n_qa) * 100, 1),
        "oodRefusalRate": round((refused_ok / n_ref) * 100, 1),
        "refusalAccuracy": round((combined_refusal_ok / max(1, total_refusal_eval)) * 100, 1),
        "crossLessonCounterexampleRate": round((cross_hits / max(1, cross_total)) * 100, 1) if cross_total else None,
        "rerankTriggerRate": round((rerank_triggered / max(1, len(selected))) * 100, 1),
        "avgRetrievalMs": round(sum(latencies) / max(1, len(latencies)), 1),
        "p95RetrievalMs": round(_percentile(latencies, 0.95), 1),
        "unauthorizedLeakRate": round((leaked_count / max(1, len(sec_cases))) * 100, 1),
        "bySplit": by_split,
        "cases": case_details,
    }


def _stratified_sample(cases: List[Dict[str, Any]], sample_size: int) -> List[Dict[str, Any]]:
    """Select balanced cases across answerable categories (round-robin) rather than only the first N cases."""
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for c in cases:
        buckets.setdefault(c["category"], []).append(c)
    picked: List[Dict[str, Any]] = []
    idx = 0
    cat_names = list(buckets.keys())
    while len(picked) < sample_size and cat_names:
        progressed = False
        for cat in cat_names:
            if idx < len(buckets[cat]):
                picked.append(buckets[cat][idx])
                progressed = True
                if len(picked) >= sample_size:
                    break
        if not progressed:
            break
        idx += 1
    return picked


def run_e2e_pipeline_check() -> Dict[str, Any]:
    """Lightweight end-to-end check covering intent routing, rewrite trigger, retrieval, and refusal gate."""
    probes = [
        {"id": "E2E-1", "query": "这段 Lua 脚本怎么写的", "history": [], "lessonTitle": "Redisson 分布式锁",
         "expectIntent": "CODE_EXPLAIN", "expectRewrite": False, "expectRefuse": False, "purchased": [1, 2]},
        {"id": "E2E-2", "query": "那它怎么自动续期？",
         "history": [{"role": "user", "content": "Redisson 锁是什么？"}, {"role": "assistant", "content": "分布式锁"}],
         "lessonTitle": "Redisson 分布式锁",
         "expectIntent": "GENERAL", "expectRewrite": True, "expectRefuse": False, "purchased": [1, 2]},
        {"id": "E2E-3", "query": "明天北京天气怎么样？", "history": [], "lessonTitle": "",
         "expectIntent": "GENERAL", "expectRewrite": False, "expectRefuse": True, "purchased": [1, 2]},
    ]
    results = []
    passed_cnt = 0
    for p in probes:
        intent = _heuristic_intent(p["query"])
        rewrite_trigger = should_trigger_llm_rewrite(p["query"], p["history"], p["lessonTitle"])
        learner = LearnerContext(user_id=1003, purchased_course_ids=p["purchased"])
        ret = hybrid_retrieve(p["query"], learner, top_k=3, mode="hybrid_rrf_boost")
        ok = (
            intent == p["expectIntent"]
            and rewrite_trigger == p["expectRewrite"]
            and bool(ret["shouldRefuse"]) == p["expectRefuse"]
        )
        if ok:
            passed_cnt += 1
        results.append(
            {
                "id": p["id"],
                "query": p["query"],
                "intent": intent,
                "rewriteTriggered": rewrite_trigger,
                "refused": bool(ret["shouldRefuse"]),
                "retrievalMs": ret["retrievalMs"],
                "passed": ok,
            }
        )
    return {
        "total": len(probes),
        "passed": passed_cnt,
        "passRate": round(passed_cnt / max(1, len(probes)) * 100, 1),
        "cases": results,
    }


def run_rerank_ablation(split: str = "dev") -> Dict[str, Any]:
    """Compare off / conditional / top_n / full rerank policies on a fixed split."""
    policies = ["off", "conditional", "top_n", "full"]
    reports = []
    for pol in policies:
        rep = _eval_strategy("hybrid_rrf_boost", rerank_policy=pol, split=split)
        reports.append({k: v for k, v in rep.items() if k != "cases"})
    return {"split": split, "policies": reports}


def parse_judge_json(raw: str) -> Optional[Dict[str, Any]]:
    """Extract and clamp LLM-as-a-Judge JSON scores in [0.0, 1.0]."""
    if not raw:
        return None
    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None

    def _clamp(val: Any) -> float:
        try:
            return round(max(0.0, min(1.0, float(val))), 3)
        except (TypeError, ValueError):
            return 0.0

    return {
        "faithfulness": _clamp(parsed.get("faithfulness")),
        "answerRelevancy": _clamp(parsed.get("answer_relevancy", parsed.get("answerRelevancy"))),
        "citationAccuracy": _clamp(parsed.get("citation_accuracy", parsed.get("citationAccuracy"))),
        "hasHallucination": bool(parsed.get("has_hallucination", parsed.get("hasHallucination", False))),
        "rationale": str(parsed.get("rationale") or "")[:300],
    }


def _evaluate_generation_with_judge(sample_size: int = 6) -> Dict[str, Any]:
    """
    End-to-end LLM-as-a-Judge evaluation on stratified sampled QA cases:
      1. Run full hybrid_rrf_boost retrieval + generate real RAG answer
      2. Judge Faithfulness (groundedness), Answer Relevancy, and Citation Accuracy
    """
    if not settings.deepseek_api_key:
        return {
            "enabled": False,
            "status": "SKIPPED_NO_API_KEY",
            "message": "未配置 DEEPSEEK_API_KEY，跳过端到端 LLM-as-a-Judge 忠实度评测",
            "cases": [],
        }

    answerable = [c for c in EVAL_CASES if c["category"] in ANSWERABLE_CATEGORIES]
    qa_cases = _stratified_sample(answerable, max(1, sample_size))
    judge_model_name = settings.judge_model.strip() or settings.deepseek_model
    client = OpenAI(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        timeout=30.0,
    )

    judge_cases: List[Dict[str, Any]] = []
    t0 = time.perf_counter()

    for c in qa_cases:
        learner = LearnerContext(
            user_id=c["userId"],
            purchased_course_ids=c["purchased"],
            current_course_id=c["courseId"],
            current_lesson_id=c["lessonId"],
        )
        retrieval = hybrid_retrieve(c["query"], learner, top_k=4, mode="hybrid_rrf_boost")
        chunks = retrieval["chunks"]
        if not chunks:
            judge_cases.append(
                {
                    "id": c["id"],
                    "category": c["category"],
                    "query": c["query"],
                    "faithfulness": 0.0,
                    "answerRelevancy": 0.0,
                    "citationAccuracy": 0.0,
                    "hasHallucination": False,
                    "rationale": "未召回任何片段，跳过生成评判",
                }
            )
            continue

        rag_messages = build_rag_messages(
            learner=learner,
            chunks=chunks,
            query=c["query"],
            intent="CONCEPT_QA",
            history_turns=0,
        )
        try:
            gen_resp = client.chat.completions.create(
                model=settings.deepseek_model,
                messages=rag_messages,
                temperature=0.2,
                max_tokens=500,
            )
            answer = (gen_resp.choices[0].message.content or "").strip()

            context_preview = "\n\n".join(
                f"[{i}] 《{ch['course_title']}》/{ch['lesson_title']}:\n{(ch.get('llm_content') or ch['content'])[:700]}"
                for i, ch in enumerate(chunks, start=1)
            )
            judge_prompt = f"""你是严格的 RAG 评测裁判（LLM-as-a-Judge）。请仅根据【检索证据】评判【AI 助教回答】是否存在幻觉、是否切题、引用编号 `[1]`..`[{len(chunks)}]` 是否准确。

【学员提问】
{c['query']}

【检索证据】
{context_preview}

【AI 助教回答】
{answer}

请严格输出 JSON（所有分值在 0.0 到 1.0 之间）：
{{"faithfulness": 0.95, "answer_relevancy": 0.90, "citation_accuracy": 0.90, "has_hallucination": false, "rationale": "一句话说明理由"}}"""

            judge_resp = client.chat.completions.create(
                model=judge_model_name,
                messages=[{"role": "user", "content": judge_prompt}],
                temperature=0.0,
                max_tokens=220,
            )
            parsed = parse_judge_json(judge_resp.choices[0].message.content or "")
            if parsed:
                judge_cases.append(
                    {
                        "id": c["id"],
                        "category": c["category"],
                        "query": c["query"],
                        "answerPreview": answer[:220],
                        **parsed,
                    }
                )
            else:
                judge_cases.append(
                    {
                        "id": c["id"],
                        "category": c["category"],
                        "query": c["query"],
                        "faithfulness": 0.0,
                        "answerRelevancy": 0.0,
                        "citationAccuracy": 0.0,
                        "hasHallucination": True,
                        "rationale": "裁判输出 JSON 解析失败",
                    }
                )
        except Exception as exc:
            logger.warning("LLM-as-a-Judge failed on case %s: %s", c["id"], exc)
            judge_cases.append(
                {
                    "id": c["id"],
                    "category": c["category"],
                    "query": c["query"],
                    "faithfulness": 0.0,
                    "answerRelevancy": 0.0,
                    "citationAccuracy": 0.0,
                    "hasHallucination": False,
                    "rationale": f"调用异常：{exc}",
                }
            )

    n = max(1, len(judge_cases))
    avg_faithfulness = round(sum(x["faithfulness"] for x in judge_cases) / n, 3)
    avg_relevancy = round(sum(x["answerRelevancy"] for x in judge_cases) / n, 3)
    avg_citation = round(sum(x["citationAccuracy"] for x in judge_cases) / n, 3)
    hallucination_rate = round(
        (sum(1 for x in judge_cases if x.get("hasHallucination")) / n) * 100.0, 1
    )

    return {
        "enabled": True,
        "status": "COMPLETED",
        "sampling": "stratified",
        "sameModelWarning": judge_model_name == settings.deepseek_model,
        "judgeModel": judge_model_name,
        "sampleCount": len(judge_cases),
        "avgFaithfulness": avg_faithfulness,
        "avgAnswerRelevancy": avg_relevancy,
        "avgCitationAccuracy": avg_citation,
        "hallucinationRate": hallucination_rate,
        "elapsedMs": int((time.perf_counter() - t0) * 1000),
        "cases": judge_cases,
    }


def run_full_evaluation(
    run_name: str = "知源 RAG 60 题分级对比评测",
    include_judge: bool = False,
    judge_sample_size: int = 6,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    strategies = [
        _eval_strategy("vector_only"),
        _eval_strategy("hybrid_rrf"),
        _eval_strategy("hybrid_rrf_boost"),
    ]
    e2e_check = run_e2e_pipeline_check()
    judge_result = _evaluate_generation_with_judge(judge_sample_size) if include_judge else None
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    summary: Dict[str, Any] = {
        "strategies": [
            {k: v for k, v in s.items() if k != "cases"} for s in strategies
        ],
        "e2ePipelineCheck": e2e_check,
        "totalElapsedMs": elapsed_ms,
        "caseCount": len(EVAL_CASES),
        "splitCounts": {
            "dev": sum(1 for c in EVAL_CASES if c.get("split") == "dev"),
            "holdout": sum(1 for c in EVAL_CASES if c.get("split") == "holdout"),
        },
    }
    if judge_result is not None:
        summary["generationJudge"] = {k: v for k, v in judge_result.items() if k != "cases"}

    details = strategies[-1]["cases"]  # Full strategy per-case breakdown
    if judge_result and judge_result.get("cases"):
        judge_by_id = {jc["id"]: jc for jc in judge_result["cases"]}
        for item in details:
            if item["id"] in judge_by_id:
                item["judge"] = judge_by_id[item["id"]]

    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO rag_eval_runs (run_name, embedder, case_count, summary_json, details_json)
                VALUES (%s, %s, %s, %s::jsonb, %s::jsonb)
                RETURNING id, created_at
                """,
                (
                    run_name,
                    embedder.backend_name,
                    len(EVAL_CASES),
                    json.dumps(summary, ensure_ascii=False),
                    json.dumps(details, ensure_ascii=False),
                ),
            )
            row = cur.fetchone()
            conn.commit()

    return {
        "id": int(row["id"]),
        "runName": run_name,
        "embedder": embedder.backend_name,
        "caseCount": len(EVAL_CASES),
        "createdAt": row["created_at"].isoformat(),
        "summary": summary,
        "details": details,
    }


def get_latest_evaluation() -> Dict[str, Any] | None:
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, run_name, embedder, case_count, summary_json, details_json, created_at FROM rag_eval_runs ORDER BY id DESC LIMIT 1"
            )
            row = cur.fetchone()
            if not row:
                return None
    return {
        "id": int(row["id"]),
        "runName": row["run_name"],
        "embedder": row["embedder"],
        "caseCount": int(row["case_count"]),
        "createdAt": row["created_at"].isoformat(),
        "summary": json.loads(row["summary_json"]) if isinstance(row["summary_json"], str) else row["summary_json"],
        "details": json.loads(row["details_json"]) if isinstance(row["details_json"], str) else row["details_json"],
    }
