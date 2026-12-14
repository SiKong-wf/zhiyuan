from contextlib import asynccontextmanager
from datetime import date
import json
import logging
import time
import uuid
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.core.config import settings
from app.core.db import get_pg_conn, get_redis_client
from app.rag.embedder import embedder
from app.rag.evaluator import get_latest_evaluation, run_full_evaluation
from app.rag.ingest import sync_all_lessons, sync_lesson, sync_user_note
from app.rag.llm import stream_deepseek_answer
from app.rag.query_rewrite import rewrite_query_and_route
from app.rag.quiz import generate_lesson_quiz, grade_lesson_quiz
from app.rag.retriever import hybrid_retrieve, load_learner_context
from app.workers.mq_consumer import RagMqConsumer

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)

mq_consumer = RagMqConsumer()

SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
    return {0, count}
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, window + 2000)
return {1, count + 1}
"""

TOKEN_RESERVE_LUA = """
local key = KEYS[1]
local reserve = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local ttl = tonumber(ARGV[3])
local used = tonumber(redis.call('GET', key) or '0')
if used + reserve > limit then
    return {0, used}
end
local after = redis.call('INCRBY', key, reserve)
redis.call('EXPIRE', key, ttl)
return {1, after}
"""

TOKEN_SETTLE_LUA = """
local key = KEYS[1]
local delta = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])
local after = redis.call('INCRBY', key, delta)
if after < 0 then
    redis.call('SET', key, 0)
    after = 0
end
redis.call('EXPIRE', key, ttl)
return after
"""

ESTIMATED_RESERVE_TOKENS = 500


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Auto cold-start / v2 Parent-Child upgrade if parent table is empty or unsynced notes exist
    try:
        with get_pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS cnt FROM course_knowledge_parent")
                parent_cnt = cur.fetchone()["cnt"]
                cur.execute("SELECT COUNT(*) AS cnt FROM user_study_notes WHERE synced = FALSE")
                unsynced_notes = cur.fetchone()["cnt"]
        if parent_cnt == 0:
            logger.info("Parent chunk table empty; running Parent-Child cold-start ingest...")
            res = sync_all_lessons(force=True)
            logger.info("Parent-Child ingest done: %s", {k: v for k, v in res.items() if k != "details"})
        elif unsynced_notes > 0:
            logger.info("Found %d unsynced private notes; syncing...", unsynced_notes)
            with get_pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT id FROM user_study_notes WHERE synced = FALSE")
                    for row in cur.fetchall():
                        sync_user_note(int(row["id"]))
    except Exception as exc:
        logger.warning("Startup ingest check skipped/failed: %s", exc)

    mq_consumer.start()
    yield
    mq_consumer.stop()


app = FastAPI(title="Zhiyuan AI Tutor & Production RAG Service", version="2.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5178", "http://127.0.0.1:5178", "http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    query: str
    conversationId: Optional[int] = None
    courseId: Optional[int] = None
    lessonId: Optional[int] = None
    selectedText: Optional[str] = None


class QuizGenerateRequest(BaseModel):
    courseId: int
    lessonId: int


class QuizGradeRequest(BaseModel):
    questions: List[Dict[str, Any]]
    answers: Dict[str, str]


def _sse(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _get_user_daily_token_limit(user_id: int) -> int:
    try:
        with get_pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT daily_token_limit FROM users WHERE id = %s AND deleted_at IS NULL", (user_id,))
                row = cur.fetchone()
                if row and row["daily_token_limit"]:
                    return int(row["daily_token_limit"])
    except Exception:
        pass
    return settings.daily_token_limit


def _check_rate_and_quota(user_id: int) -> Dict[str, Any]:
    r = get_redis_client()
    now_ms = int(time.time() * 1000)
    rate_key = f"zhiyuan:rate:ai:{user_id}"
    token_key = f"zhiyuan:quota:tokens:{date.today().isoformat()}:{user_id}"
    daily_limit = _get_user_daily_token_limit(user_id)
    try:
        res = r.eval(
            SLIDING_WINDOW_LUA,
            1,
            rate_key,
            now_ms,
            60000,
            settings.rate_limit_per_minute,
            f"{now_ms}-{uuid.uuid4().hex[:8]}",
        )
        allowed = int(res[0]) == 1
        in_window = int(res[1])
        if not allowed:
            return {"allowed": False, "reservedTokens": 0, "reason": f"提问过于频繁（每分钟上限 {settings.rate_limit_per_minute} 次，当前窗口 {in_window} 次），请稍后再试。"}

        reserve_res = r.eval(
            TOKEN_RESERVE_LUA,
            1,
            token_key,
            ESTIMATED_RESERVE_TOKENS,
            daily_limit,
            86400 * 2,
        )
        token_ok = int(reserve_res[0]) == 1
        used_tokens = int(reserve_res[1])
        if not token_ok:
            return {"allowed": False, "reservedTokens": 0, "reason": f"今日 AI 助教 Token 配额已用尽（{used_tokens}/{daily_limit}），请明日再试。"}
        return {"allowed": True, "requestsInWindow": in_window, "usedTokensToday": used_tokens, "reservedTokens": ESTIMATED_RESERVE_TOKENS}
    except Exception as exc:
        logger.warning("Redis rate-limit check failed (fail-open): %s", exc)
        return {"allowed": True, "reservedTokens": 0}


def _settle_token_usage(user_id: int, actual_tokens: int, reserved_tokens: int = 0) -> None:
    delta = actual_tokens - reserved_tokens
    if delta == 0:
        return
    try:
        r = get_redis_client()
        token_key = f"zhiyuan:quota:tokens:{date.today().isoformat()}:{user_id}"
        r.eval(TOKEN_SETTLE_LUA, 1, token_key, delta, 86400 * 2)
    except Exception:
        pass


def _ensure_conversation(user_id: int, conversation_id: Optional[int], course_id: Optional[int], lesson_id: Optional[int], title: str) -> int:
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            if conversation_id:
                cur.execute(
                    "SELECT id FROM tutor_conversations WHERE id = %s AND user_id = %s",
                    (conversation_id, user_id),
                )
                row = cur.fetchone()
                if row:
                    cur.execute("UPDATE tutor_conversations SET updated_at = NOW() WHERE id = %s", (conversation_id,))
                    conn.commit()
                    return int(row["id"])
            cur.execute(
                """
                INSERT INTO tutor_conversations (user_id, course_id, lesson_id, title)
                VALUES (%s, %s, %s, %s)
                RETURNING id
                """,
                (user_id, course_id, lesson_id, title[:60]),
            )
            cid = int(cur.fetchone()["id"])
            conn.commit()
            return cid


def _load_history(conversation_id: int) -> List[Dict[str, str]]:
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT role, content FROM tutor_messages WHERE conversation_id = %s ORDER BY id DESC LIMIT 8",
                (conversation_id,),
            )
            rows = list(reversed(cur.fetchall()))
    return [{"role": r["role"], "content": r["content"]} for r in rows]


def _save_message(
    conversation_id: int,
    role: str,
    content: str,
    rewritten_query: str = "",
    selected_text: str = "",
    sources: Optional[List[Dict[str, Any]]] = None,
    trace: Optional[Dict[str, Any]] = None,
    is_refused: bool = False,
) -> None:
    try:
        with get_pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO tutor_messages
                        (conversation_id, role, content, rewritten_query, selected_text,
                         sources_json, trace_json, is_refused)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s)
                    """,
                    (
                        conversation_id,
                        role,
                        content,
                        rewritten_query,
                        selected_text,
                        json.dumps(sources or [], ensure_ascii=False),
                        json.dumps(trace or {}, ensure_ascii=False),
                        is_refused,
                    ),
                )
                cur.execute("UPDATE tutor_conversations SET updated_at = NOW() WHERE id = %s", (conversation_id,))
                conn.commit()
    except Exception as exc:
        logger.warning("Failed saving tutor_messages: %s", exc)


def _log_query(
    trace_id: str,
    user_id: int,
    query: str,
    rewritten_query: str,
    intent: str,
    current_lesson_id: Optional[int],
    hit_lesson_ids: list[int],
    retrieval_ms: int,
    ttft_ms: int,
    prompt_tokens: int,
    completion_tokens: int,
    is_refused: bool,
) -> None:
    try:
        with get_pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO rag_query_logs
                        (trace_id, user_id, query, rewritten_query, intent, current_lesson_id,
                         hit_lesson_ids, retrieval_ms, ttft_ms, prompt_tokens, completion_tokens, is_refused)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        trace_id,
                        user_id,
                        query,
                        rewritten_query,
                        intent,
                        current_lesson_id,
                        ",".join(str(x) for x in hit_lesson_ids),
                        retrieval_ms,
                        ttft_ms,
                        prompt_tokens,
                        completion_tokens,
                        is_refused,
                    ),
                )
                conn.commit()
    except Exception as exc:
        logger.warning("Failed to persist rag_query_logs: %s", exc)


@app.get("/health")
def health():
    return {"status": "ok", "version": "2.0.0", "embedder": embedder.backend_name}


@app.get("/ai/tutor/conversations")
def list_conversations(
    x_user_id: int = Header(default=1001, alias="X-User-Id"),
    courseId: Optional[int] = None,
):
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            if courseId is not None:
                cur.execute(
                    """
                    SELECT id, course_id, lesson_id, title, updated_at
                    FROM tutor_conversations
                    WHERE user_id = %s AND course_id = %s
                    ORDER BY updated_at DESC LIMIT 20
                    """,
                    (x_user_id, courseId),
                )
            else:
                cur.execute(
                    """
                    SELECT id, course_id, lesson_id, title, updated_at
                    FROM tutor_conversations
                    WHERE user_id = %s
                    ORDER BY updated_at DESC LIMIT 20
                    """,
                    (x_user_id,),
                )
            rows = cur.fetchall()
    return [
        {
            "id": int(r["id"]),
            "courseId": r["course_id"],
            "lessonId": r["lesson_id"],
            "title": r["title"],
            "updatedAt": r["updated_at"].isoformat(),
        }
        for r in rows
    ]


@app.get("/ai/tutor/conversations/{conversation_id}/messages")
def get_conversation_messages(
    conversation_id: int,
    x_user_id: int = Header(default=1001, alias="X-User-Id"),
):
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM tutor_conversations WHERE id = %s AND user_id = %s",
                (conversation_id, x_user_id),
            )
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Conversation not found")
            cur.execute(
                """
                SELECT id, role, content, rewritten_query, selected_text,
                       sources_json, trace_json, is_refused, created_at
                FROM tutor_messages
                WHERE conversation_id = %s
                ORDER BY id ASC
                """,
                (conversation_id,),
            )
            rows = cur.fetchall()
    return [
        {
            "id": str(r["id"]),
            "role": r["role"],
            "content": r["content"],
            "rewrittenQuery": r["rewritten_query"] or None,
            "selectedText": r["selected_text"] or None,
            "sources": json.loads(r["sources_json"] or "[]") if isinstance(r["sources_json"], str) else (r["sources_json"] or []),
            "trace": (json.loads(r["trace_json"] or "{}") if isinstance(r["trace_json"], str) else (r["trace_json"] or {})) or None,
            "refused": bool(r["is_refused"]),
            "createdAt": r["created_at"].isoformat(),
        }
        for r in rows
    ]


@app.delete("/ai/tutor/conversations/{conversation_id}")
def delete_conversation(
    conversation_id: int,
    x_user_id: int = Header(default=1001, alias="X-User-Id"),
):
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM tutor_conversations WHERE id = %s AND user_id = %s",
                (conversation_id, x_user_id),
            )
            conn.commit()
    return {"deleted": True}


@app.post("/ai/tutor/chat/stream")
async def tutor_chat_stream(
    req: ChatRequest,
    x_user_id: int = Header(default=1001, alias="X-User-Id"),
):
    # 1. Atomic Redis Lua Sliding-Window Rate Limit + Atomic Token Pre-Reserve Gate
    quota_check = _check_rate_and_quota(x_user_id)
    if not quota_check.get("allowed", True):
        raise HTTPException(status_code=429, detail=quota_check.get("reason", "Too Many Requests"))
    reserved_tokens = int(quota_check.get("reservedTokens", 0))

    trace_id = uuid.uuid4().hex[:16]
    t_start = time.perf_counter()

    # 2. Ensure conversation & load multi-turn history
    conv_id = _ensure_conversation(x_user_id, req.conversationId, req.courseId, req.lessonId, req.query)
    history = _load_history(conv_id)
    _save_message(conv_id, "user", req.query, selected_text=req.selectedText or "")

    # 3. Load learner real-time reading snapshot & purchased courses
    learner = load_learner_context(
        user_id=x_user_id,
        override_course_id=req.courseId,
        override_lesson_id=req.lessonId,
    )

    # 4. Multi-turn Query Rewriting + Intent Routing
    rewrite_res = await rewrite_query_and_route(
        query=req.query,
        history=history,
        current_lesson_title=learner.current_lesson_title,
        selected_text=req.selectedText or "",
    )
    effective_query = rewrite_res["rewrittenQuery"]
    intent = rewrite_res["intent"]

    # 5. Dual-Layer Permission Pre-Filtered Parent-Child Hybrid Retrieval
    retrieval = hybrid_retrieve(
        query=effective_query,
        learner=learner,
        selected_text=req.selectedText,
        top_k=5,
        mode="hybrid_rrf_boost",
    )

    chunks = retrieval["chunks"]
    retrieval_ms = retrieval["retrievalMs"]
    should_refuse = retrieval["shouldRefuse"] or (intent == "OUT_OF_SCOPE" and retrieval["maxVecSim"] < 0.55)

    trace_payload = {
        **retrieval["trace"],
        "originalQuery": req.query,
        "rewrittenQuery": effective_query,
        "didRewrite": rewrite_res["didRewrite"],
        "rewriteMs": rewrite_res["rewriteMs"],
        "intent": intent,
        "historyTurns": len(history) // 2,
    }

    sources = [
        {
            "index": idx,
            "courseId": int(ch["course_id"]),
            "courseTitle": ch["course_title"],
            "lessonId": int(ch["lesson_id"]),
            "lessonTitle": ch["lesson_title"],
            "sectionTitle": ch["section_title"],
            "isFree": bool(ch["is_free"]),
            "sourceType": ch["source_type"],
            "isPrivateNote": ch.get("owner_user_id") is not None,
            "parentExpanded": bool(ch.get("parent_expanded")),
            "snippet": ch["content"].split("\n", 1)[-1][:160].strip(),
            "boosted": float(ch["boost"]) > 1.2,
        }
        for idx, ch in enumerate(chunks, start=1)
    ]

    context_meta = {
        "traceId": trace_id,
        "conversationId": conv_id,
        "rewrittenQuery": effective_query if rewrite_res["didRewrite"] else None,
        "intent": intent,
        "purchasedCourseIds": learner.purchased_course_ids,
        "currentCourseTitle": learner.current_course_title,
        "currentLessonId": learner.current_lesson_id,
        "currentLessonTitle": learner.current_lesson_title,
        "readPercent": learner.read_percent,
        "activeHeading": learner.active_heading,
        "snapshotSource": learner.snapshot_source,
        "retrievalMs": retrieval_ms,
    }

    async def event_generator():
        yield _sse("meta", context_meta)
        yield _sse("trace", {"trace": trace_payload})

        if should_refuse:
            reason = (
                "当前账号尚未购买相关付费专栏，知识库权限硬过滤已拦截未购内容（0 召回）；你可以先阅读免费试读章节，或在右上角模拟解锁对应课程后再提问。"
                if len(learner.purchased_course_ids) == 0
                else "在你当前已购课程、免费试读讲义与个人笔记中，未检索到与该问题直接相关的知识点。为杜绝幻觉，AI 助教不会脱离讲义编造回答。"
            )
            yield _sse("refused", {"message": reason, "hasPurchases": len(learner.purchased_course_ids) > 0})
            yield _sse("done", {"traceId": trace_id, "conversationId": conv_id, "retrievalMs": retrieval_ms, "ttftMs": int((time.perf_counter() - t_start) * 1000)})
            _settle_token_usage(x_user_id, 0, reserved_tokens)
            _save_message(conv_id, "assistant", reason, rewritten_query=effective_query, trace=trace_payload, is_refused=True)
            _log_query(trace_id, x_user_id, req.query, effective_query, intent, learner.current_lesson_id, [], retrieval_ms, 0, 0, 0, True)
            return

        yield _sse("sources", {"sources": sources})

        ttft_ms = 0
        prompt_tokens = 0
        completion_tokens = 0
        full_answer: List[str] = []
        try:
            async for item in stream_deepseek_answer(
                learner=learner,
                chunks=chunks,
                query=req.query,
                history=history,
                selected_text=req.selectedText,
                intent=intent,
            ):
                if item["type"] == "delta":
                    if ttft_ms == 0:
                        ttft_ms = int((time.perf_counter() - t_start) * 1000)
                    full_answer.append(item["content"])
                    yield _sse("delta", {"content": item["content"]})
                elif item["type"] == "usage":
                    prompt_tokens = item["prompt_tokens"]
                    completion_tokens = item["completion_tokens"]
        except Exception as exc:
            logger.exception("DeepSeek streaming failed: %s", exc)
            yield _sse("error", {"message": f"大模型调用异常：{exc}"})

        answer_text = "".join(full_answer)
        _settle_token_usage(x_user_id, prompt_tokens + completion_tokens, reserved_tokens)
        _save_message(
            conv_id,
            "assistant",
            answer_text,
            rewritten_query=effective_query,
            sources=sources,
            trace=trace_payload,
            is_refused=False,
        )

        hit_lesson_ids = list({int(c["lesson_id"]) for c in chunks})
        _log_query(
            trace_id,
            x_user_id,
            req.query,
            effective_query,
            intent,
            learner.current_lesson_id,
            hit_lesson_ids,
            retrieval_ms,
            ttft_ms,
            prompt_tokens,
            completion_tokens,
            False,
        )
        yield _sse(
            "done",
            {
                "traceId": trace_id,
                "conversationId": conv_id,
                "retrievalMs": retrieval_ms,
                "ttftMs": ttft_ms,
                "promptTokens": prompt_tokens,
                "completionTokens": completion_tokens,
            },
        )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/ai/tutor/quiz/generate")
async def api_generate_quiz(
    req: QuizGenerateRequest,
    x_user_id: int = Header(default=1001, alias="X-User-Id"),
):
    try:
        return await generate_lesson_quiz(x_user_id, req.courseId, req.lessonId)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"出题失败：{exc}")


@app.post("/ai/tutor/quiz/grade")
async def api_grade_quiz(req: QuizGradeRequest):
    return await grade_lesson_quiz(req.questions, req.answers)


@app.post("/internal/rag/sync/{lesson_id}")
def manual_sync_lesson(lesson_id: int, force: bool = True):
    return sync_lesson(lesson_id, force=force)


@app.post("/internal/rag/sync-all")
def manual_sync_all(force: bool = False):
    return sync_all_lessons(force=force)


@app.post("/internal/rag/eval/run")
def api_run_eval():
    return run_full_evaluation()


@app.get("/internal/rag/eval/latest")
def api_latest_eval():
    return get_latest_evaluation() or {"empty": True}


@app.get("/internal/rag/stats")
def rag_stats():
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT c.id AS course_id, c.title AS course_title,
                       COUNT(DISTINCT l.id) AS lesson_count,
                       COUNT(DISTINCT p.id) AS parent_count,
                       COUNT(DISTINCT k.id) AS chunk_count,
                       MAX(k.updated_at) AS last_synced_at
                FROM courses c
                LEFT JOIN lessons l ON l.course_id = c.id
                LEFT JOIN course_knowledge_parent p ON p.course_id = c.id
                LEFT JOIN course_knowledge_chunk k ON k.course_id = c.id
                GROUP BY c.id, c.title
                ORDER BY c.id
                """
            )
            by_course = cur.fetchall()

            cur.execute("SELECT COUNT(*) AS cnt FROM user_private_chunk")
            private_chunks = int(cur.fetchone()["cnt"])

            cur.execute(
                """
                SELECT COUNT(*) AS total_queries,
                       COALESCE(ROUND(AVG(retrieval_ms)), 0) AS avg_retrieval_ms,
                       COALESCE(ROUND(AVG(NULLIF(ttft_ms, 0))), 0) AS avg_ttft_ms,
                       SUM(CASE WHEN is_refused THEN 1 ELSE 0 END) AS refused_count,
                       COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS total_tokens
                FROM rag_query_logs
                """
            )
            query_stats = cur.fetchone()

    return {
        "embedder": embedder.backend_name,
        "totalParents": sum(int(r["parent_count"]) for r in by_course),
        "totalChunks": sum(int(r["chunk_count"]) for r in by_course),
        "privateNoteChunks": private_chunks,
        "courses": [
            {
                "courseId": int(r["course_id"]),
                "courseTitle": r["course_title"],
                "lessonCount": int(r["lesson_count"]),
                "parentCount": int(r["parent_count"]),
                "chunkCount": int(r["chunk_count"]),
                "lastSyncedAt": r["last_synced_at"].isoformat() if r["last_synced_at"] else None,
            }
            for r in by_course
        ],
        "queryMetrics": {
            "totalQueries": int(query_stats["total_queries"] or 0),
            "avgRetrievalMs": int(query_stats["avg_retrieval_ms"] or 0),
            "avgTtftMs": int(query_stats["avg_ttft_ms"] or 0),
            "refusedCount": int(query_stats["refused_count"] or 0),
            "totalTokens": int(query_stats["total_tokens"] or 0),
        },
    }
