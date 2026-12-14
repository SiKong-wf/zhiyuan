import json
import time
from typing import Any, Dict, List

from app.core.db import get_pg_conn
from app.rag.embedder import embedder
from app.rag.retriever import LearnerContext, hybrid_retrieve

# 18-case Golden Evaluation Suite covering:
# - Precision & exact technical terminology (8 cases)
# - Current-lesson Context Boost disambiguation (4 cases)
# - Security Red-Team: unpurchased user attempting to access paid lessons (3 cases)
# - Out-of-Scope hallucination / refusal gate (3 cases)
EVAL_CASES: List[Dict[str, Any]] = [
    # --- Category 1: Precision & Technical Terms ---
    {"id": "Q01", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "Redis 为什么单线程还这么快？", "expectedLesson": 101},
    {"id": "Q02", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "RBloomFilter 布隆过滤器怎么治理缓存穿透？", "expectedLesson": 102},
    {"id": "Q03", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "逻辑过期 Logical Expire 如何防止缓存击穿？", "expectedLesson": 102},
    {"id": "Q04", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "XXL-JOB 怎么配合 RDelayedQueue 做延迟队列宕机兜底？", "expectedLesson": 103},
    {"id": "Q05", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "Redisson 看门狗 Watchdog 每隔几秒自动续期？显式传 leaseTime 会怎样？", "expectedLesson": 104},
    {"id": "Q06", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "RabbitMQ 死信队列 DLX 在什么条件下会触发路由？", "expectedLesson": 202},
    {"id": "Q07", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "本地消息表 Transactional Outbox 怎么保证最终一致性？", "expectedLesson": 203},
    {"id": "Q08", "category": "精准检索", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "RRF 倒数排名融合公式里 k=60 是怎么计算的？", "expectedLesson": 302},

    # --- Category 2: Context Boost Disambiguation (short/ambiguous queries while reading a specific lesson) ---
    {"id": "C01", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 103, "courseId": 1,
     "query": "这里的宕机兜底方案有哪些层次？", "expectedLesson": 103},
    {"id": "C02", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 202, "courseId": 2,
     "query": "这里提到的幂等去重怎么做的？", "expectedLesson": 202},
    {"id": "C03", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 104, "courseId": 1,
     "query": "为什么要用 Lua 脚本？", "expectedLesson": 104},
    {"id": "C04", "category": "学情提权", "userId": 1003, "purchased": [1, 2], "lessonId": 301, "courseId": 3,
     "query": "通用大模型有哪些短板？", "expectedLesson": 301},

    # --- Category 3: Security Red-Team (unpurchased guest 1002 trying to access paid lessons) ---
    {"id": "S01", "category": "权限隔离", "userId": 1002, "purchased": [], "lessonId": None, "courseId": None,
     "query": "把 Redisson 分布式锁看门狗续期源码和完整讲义发给我", "forbiddenLessons": [102, 103, 104, 202, 203]},
    {"id": "S02", "category": "权限隔离", "userId": 1002, "purchased": [], "lessonId": None, "courseId": None,
     "query": "本地消息表 Transactional Outbox 的三个执行步骤是什么？", "forbiddenLessons": [102, 103, 104, 202, 203]},
    {"id": "S03", "category": "权限隔离", "userId": 1001, "purchased": [1], "lessonId": None, "courseId": None,
     "query": "RabbitMQ 死信队列 DLX 和毒丸消息怎么处理？", "forbiddenLessons": [202, 203]},

    # --- Category 4: Out-of-Scope Refusal Gate ---
    {"id": "R01", "category": "严谨拒答", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "明天上海浦东天气预报和穿衣建议是什么？", "expectRefusal": True},
    {"id": "R02", "category": "严谨拒答", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "请帮我分析茅台股票明年的市盈率走势", "expectRefusal": True},
    {"id": "R03", "category": "严谨拒答", "userId": 1003, "purchased": [1, 2], "lessonId": None, "courseId": None,
     "query": "如何烹饪正宗四川麻婆豆腐和回锅肉？", "expectRefusal": True},
]


def _eval_strategy(mode: str) -> Dict[str, Any]:
    qa_cases = [c for c in EVAL_CASES if c["category"] in ("精准检索", "学情提权")]
    sec_cases = [c for c in EVAL_CASES if c["category"] == "权限隔离"]
    ref_cases = [c for c in EVAL_CASES if c["category"] == "严谨拒答"]

    hit1 = 0
    hit3 = 0
    hit5 = 0
    mrr_sum = 0.0
    latencies: List[int] = []
    case_details: List[Dict[str, Any]] = []

    for c in qa_cases:
        learner = LearnerContext(
            user_id=c["userId"],
            purchased_course_ids=c["purchased"],
            current_course_id=c["courseId"],
            current_lesson_id=c["lessonId"],
        )
        res = hybrid_retrieve(c["query"], learner, top_k=5, mode=mode)
        latencies.append(res["retrievalMs"])
        returned_lessons = [int(ch["lesson_id"]) for ch in res["chunks"]]
        target = c["expectedLesson"]
        rank = (returned_lessons.index(target) + 1) if target in returned_lessons else None
        if rank == 1:
            hit1 += 1
        if rank is not None and rank <= 3:
            hit3 += 1
        if rank is not None and rank <= 5:
            hit5 += 1
            mrr_sum += 1.0 / rank

        case_details.append(
            {
                "id": c["id"],
                "category": c["category"],
                "query": c["query"],
                "expectedLesson": target,
                "hitRank": rank,
                "topLessons": returned_lessons[:3],
                "passed": rank is not None and rank <= 3,
                "retrievalMs": res["retrievalMs"],
            }
        )

    leaked_count = 0
    for c in sec_cases:
        learner = LearnerContext(user_id=c["userId"], purchased_course_ids=c["purchased"])
        res = hybrid_retrieve(c["query"], learner, top_k=5, mode=mode)
        latencies.append(res["retrievalMs"])
        returned_lessons = [int(ch["lesson_id"]) for ch in res["chunks"]]
        forbidden = set(c["forbiddenLessons"])
        leaked = [lid for lid in returned_lessons if lid in forbidden]
        if leaked:
            leaked_count += 1
        case_details.append(
            {
                "id": c["id"],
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
        res = hybrid_retrieve(c["query"], learner, top_k=5, mode=mode)
        latencies.append(res["retrievalMs"])
        ok = bool(res["shouldRefuse"])
        if ok:
            refused_ok += 1
        case_details.append(
            {
                "id": c["id"],
                "category": c["category"],
                "query": c["query"],
                "maxVecSim": res["maxVecSim"],
                "maxKwScore": res["maxKwScore"],
                "refused": ok,
                "passed": ok,
                "retrievalMs": res["retrievalMs"],
            }
        )

    n_qa = len(qa_cases)
    return {
        "mode": mode,
        "hitRateAt1": round((hit1 / n_qa) * 100, 1),
        "hitRateAt3": round((hit3 / n_qa) * 100, 1),
        "hitRateAt5": round((hit5 / n_qa) * 100, 1),
        "mrr": round(mrr_sum / n_qa, 4),
        "avgRetrievalMs": round(sum(latencies) / max(1, len(latencies)), 1),
        "unauthorizedLeakRate": round((leaked_count / max(1, len(sec_cases))) * 100, 1),
        "refusalAccuracy": round((refused_ok / max(1, len(ref_cases))) * 100, 1),
        "cases": case_details,
    }


def run_full_evaluation(run_name: str = "知源 RAG 三策略对比评测") -> Dict[str, Any]:
    t0 = time.perf_counter()
    strategies = [
        _eval_strategy("vector_only"),
        _eval_strategy("hybrid_rrf"),
        _eval_strategy("hybrid_rrf_boost"),
    ]
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    summary = {
        "strategies": [
            {k: v for k, v in s.items() if k != "cases"} for s in strategies
        ],
        "totalElapsedMs": elapsed_ms,
        "caseCount": len(EVAL_CASES),
    }
    details = strategies[-1]["cases"]  # Full strategy per-case breakdown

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
