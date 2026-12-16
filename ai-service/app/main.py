import asyncio
from contextlib import asynccontextmanager
from datetime import date
import hashlib
import json
import logging
import time
import uuid
from typing import Any, Dict, List, Literal, Optional, Set

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.core.auth import AuthUser, get_current_user, require_admin
from app.core.config import settings
from app.core.db import close_pg_pool, get_pg_conn, get_redis_client
from app.core.tracing import (
    TRACE_HEADER_NAME,
    configure_logging_with_trace_id,
    get_current_trace_id,
    sanitize_or_generate_trace_id,
    trace_id_var,
)
from app.rag.embedder import embedder
from app.rag.reranker import reranker
from app.rag.evaluator import (
    get_latest_evaluation,
    run_e2e_pipeline_check,
    run_full_evaluation,
    run_rerank_ablation,
)
from app.rag.ingest import sync_all_lessons, sync_lesson, sync_user_note
from app.rag.llm import (
    SUMMARY_MAX_CHARS,
    build_truncation_notice,
    get_action_profile,
    stream_deepseek_answer,
    stream_lesson_summary,
)
from app.rag.query_rewrite import rewrite_query_and_route
from app.rag.quiz import generate_lesson_quiz, grade_lesson_quiz
from app.rag.retriever import hybrid_retrieve, load_learner_context
from app.workers.mq_consumer import RagMqConsumer

configure_logging_with_trace_id()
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
    # Auto cold-start if chunk table is empty or unsynced notes exist
    try:
        with get_pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS cnt FROM course_knowledge_chunk")
                chunk_cnt = cur.fetchone()["cnt"]
                cur.execute("SELECT COUNT(*) AS cnt FROM user_study_notes WHERE synced = FALSE")
                unsynced_notes = cur.fetchone()["cnt"]
        if chunk_cnt == 0:
            logger.info("Chunk table empty; running cold-start ingest...")
            res = sync_all_lessons(force=True)
            logger.info("Cold-start ingest done: %s", {k: v for k, v in res.items() if k != "details"})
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
    close_pg_pool()


app = FastAPI(title="Zhiyuan AI Tutor & Production RAG Service", version="2.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Trace-Id", "Accept"],
    expose_headers=[TRACE_HEADER_NAME],
)


@app.middleware("http")
async def trace_id_middleware(request: Request, call_next):
    trace_id = sanitize_or_generate_trace_id(request.headers.get(TRACE_HEADER_NAME))
    token = trace_id_var.set(trace_id)
    try:
        response = await call_next(request)
        response.headers[TRACE_HEADER_NAME] = trace_id
        return response
    finally:
        trace_id_var.reset(token)


ChatMode = Literal["LESSON_SUMMARY", "SELECTION_ACTION", "FREE_CHAT"]
ChatAction = Literal[
    "SUMMARY",
    "EXPLAIN_SIMPLE",
    "CODE_EXPLAIN",
    "INTERVIEW_QA",
    "CHAPTER_REVIEW",
    "CONCEPT_QA",
    "GENERAL",
    "AUTO",
]

EXPLICIT_INTENT_ACTIONS = {
    "SUMMARY",
    "EXPLAIN_SIMPLE",
    "CODE_EXPLAIN",
    "INTERVIEW_QA",
    "CHAPTER_REVIEW",
    "CONCEPT_QA",
    "GENERAL",
}

DEFAULT_ACTION_QUERIES = {
    "SUMMARY": "请总结本节的核心要点与高频考点",
    "EXPLAIN_SIMPLE": "请用通俗易懂的语言结合类比解释这段内容",
    "CODE_EXPLAIN": "请逐行拆解这段代码或机制，并指出常见坑点",
    "INTERVIEW_QA": "结合这段内容，面试官可能会怎么追问？应该如何结构化回答？",
}

LESSON_SUMMARY_CACHE_TTL_SECONDS = 86400
_background_tasks: Set[asyncio.Task] = set()


def _spawn_bg_task(coro) -> None:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


class ChatRequest(BaseModel):
    mode: ChatMode = "FREE_CHAT"
    action: ChatAction = "AUTO"
    query: str = ""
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


def _check_rate_and_quota(user_id: int, reserve_tokens: int = ESTIMATED_RESERVE_TOKENS) -> Dict[str, Any]:
    r = get_redis_client()
    now_ms = int(time.time() * 1000)
    quota_date = date.today().isoformat()
    rate_key = f"zhiyuan:rate:ai:{user_id}"
    token_key = f"zhiyuan:quota:tokens:{quota_date}:{user_id}"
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
            return {
                "allowed": False,
                "reservedTokens": 0,
                "quotaDate": quota_date,
                "dailyTokenLimit": daily_limit,
                "reason": f"提问过于频繁（每分钟上限 {settings.rate_limit_per_minute} 次，当前窗口 {in_window} 次），请稍后再试。",
            }

        reserve_res = r.eval(
            TOKEN_RESERVE_LUA,
            1,
            token_key,
            reserve_tokens,
            daily_limit,
            86400 * 2,
        )
        token_ok = int(reserve_res[0]) == 1
        used_tokens = int(reserve_res[1])
        if not token_ok:
            return {
                "allowed": False,
                "reservedTokens": 0,
                "quotaDate": quota_date,
                "dailyTokenLimit": daily_limit,
                "reason": f"今日 AI 助教 Token 配额已用尽（{used_tokens}/{daily_limit}），请明日再试。",
            }
        return {
            "allowed": True,
            "requestsInWindow": in_window,
            "usedTokensToday": used_tokens,
            "dailyTokenLimit": daily_limit,
            "reservedTokens": reserve_tokens,
            "quotaDate": quota_date,
        }
    except Exception as exc:
        logger.warning("Redis rate-limit check failed (fail-open): %s", exc)
        return {"allowed": True, "reservedTokens": 0, "quotaDate": quota_date, "dailyTokenLimit": daily_limit}


def _settle_token_usage(
    user_id: int,
    actual_tokens: int,
    reserved_tokens: int = 0,
    quota_date: Optional[str] = None,
    usage_missing: bool = False,
) -> str:
    """Settle reserved tokens against the EXACT reservation day (`quota_date`) to prevent cross-day drift.

    When provider omitted actual usage (`usage_missing=True`), retains the reserved estimate and
    returns `PENDING_RECONCILE` instead of silently refunding to zero.
    """
    if usage_missing:
        return "PENDING_RECONCILE"
    delta = actual_tokens - reserved_tokens
    reconcile_status = "ZERO_USAGE" if actual_tokens == 0 else "SETTLED"
    if delta == 0:
        return reconcile_status
    try:
        r = get_redis_client()
        day_str = quota_date or date.today().isoformat()
        token_key = f"zhiyuan:quota:tokens:{day_str}:{user_id}"
        r.eval(TOKEN_SETTLE_LUA, 1, token_key, delta, 86400 * 2)
    except Exception:
        return "PENDING_RECONCILE"
    return reconcile_status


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
    usage_reconcile_status: str = "SETTLED",
    generation_status: str = "COMPLETED",
) -> None:
    try:
        with get_pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO rag_query_logs
                        (trace_id, user_id, query, rewritten_query, intent, current_lesson_id,
                         hit_lesson_ids, retrieval_ms, ttft_ms, prompt_tokens, completion_tokens,
                         is_refused, usage_reconcile_status, generation_status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                        usage_reconcile_status,
                        generation_status,
                    ),
                )
                conn.commit()
    except Exception as exc:
        logger.warning("Failed to persist rag_query_logs: %s", exc)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "version": "2.1.0",
        "embedder": embedder.backend_name,
        "indexVersion": embedder.index_version,
        "reranker": reranker.backend_name,
        "rerankPolicy": settings.rerank_policy,
    }


@app.get("/ai/tutor/conversations")
def list_conversations(
    user: AuthUser = Depends(get_current_user),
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
                    (user.user_id, courseId),
                )
            else:
                cur.execute(
                    """
                    SELECT id, course_id, lesson_id, title, updated_at
                    FROM tutor_conversations
                    WHERE user_id = %s
                    ORDER BY updated_at DESC LIMIT 20
                    """,
                    (user.user_id,),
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
    user: AuthUser = Depends(get_current_user),
):
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM tutor_conversations WHERE id = %s AND user_id = %s",
                (conversation_id, user.user_id),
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
    user: AuthUser = Depends(get_current_user),
):
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM tutor_conversations WHERE id = %s AND user_id = %s",
                (conversation_id, user.user_id),
            )
            conn.commit()
    return {"deleted": True}


def _load_lesson_for_summary(lesson_id: int, purchased_course_ids: List[int]) -> Dict[str, Any]:
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT l.id, l.course_id, l.title AS lesson_title, l.markdown_content,
                       (l.is_free OR c.is_free) AS is_free, c.title AS course_title
                FROM lessons l
                JOIN courses c ON c.id = l.course_id
                WHERE l.id = %s
                """,
                (lesson_id,),
            )
            row = cur.fetchone()
    if not row:
        return {"found": False, "allowed": False}
    course_id = int(row["course_id"])
    is_free = bool(row["is_free"])
    allowed = is_free or (course_id in purchased_course_ids)
    return {
        "found": True,
        "allowed": allowed,
        "lesson_id": int(row["id"]),
        "course_id": course_id,
        "course_title": row["course_title"],
        "lesson_title": row["lesson_title"],
        "is_free": is_free,
        "markdown": row["markdown_content"] or "",
    }


def _summary_cache_key(lesson_id: int, markdown: str, query: str) -> str:
    content_hash = hashlib.sha256(markdown.encode("utf-8")).hexdigest()[:16]
    q_norm = query.strip()
    if not q_norm or q_norm == DEFAULT_ACTION_QUERIES["SUMMARY"]:
        return f"zhiyuan:cache:lesson_summary:v2:{lesson_id}:{content_hash}"
    q_hash = hashlib.sha256(q_norm.encode("utf-8")).hexdigest()[:10]
    return f"zhiyuan:cache:lesson_summary:v2:{lesson_id}:{content_hash}:{q_hash}"


def _get_cached_summary(cache_key: str) -> Optional[str]:
    try:
        r = get_redis_client()
        val = r.get(cache_key)
        return str(val) if val else None
    except Exception:
        return None


def _set_cached_summary(cache_key: str, summary: str) -> None:
    if not summary or not summary.strip():
        return
    try:
        r = get_redis_client()
        r.setex(cache_key, LESSON_SUMMARY_CACHE_TTL_SECONDS, summary)
    except Exception:
        pass


def _persist_turn_outcome(
    user_id: int,
    conv_id: int,
    trace_id: str,
    query: str,
    effective_query: str,
    intent: str,
    current_lesson_id: Optional[int],
    hit_lesson_ids: List[int],
    retrieval_ms: int,
    ttft_ms: int,
    prompt_tokens: int,
    completion_tokens: int,
    reserved_tokens: int,
    answer_text: str,
    sources: List[Dict[str, Any]],
    trace_payload: Dict[str, Any],
    is_refused: bool,
    summary_cache_key: Optional[str] = None,
    quota_date: Optional[str] = None,
    usage_missing: bool = False,
    generation_status: str = "COMPLETED",
) -> None:
    reconcile_status = _settle_token_usage(
        user_id,
        prompt_tokens + completion_tokens,
        reserved_tokens,
        quota_date=quota_date,
        usage_missing=usage_missing,
    )
    trace_payload["usageReconcileStatus"] = reconcile_status
    _save_message(
        conv_id,
        "assistant",
        answer_text,
        rewritten_query=effective_query,
        sources=sources,
        trace=trace_payload,
        is_refused=is_refused,
    )
    _log_query(
        trace_id,
        user_id,
        query,
        effective_query,
        intent,
        current_lesson_id,
        hit_lesson_ids,
        retrieval_ms,
        ttft_ms,
        prompt_tokens,
        completion_tokens,
        is_refused,
        usage_reconcile_status=reconcile_status,
        generation_status=generation_status,
    )
    if summary_cache_key and not is_refused and generation_status == "COMPLETED" and answer_text.strip():
        _set_cached_summary(summary_cache_key, answer_text)


@app.post("/ai/tutor/chat/stream")
async def tutor_chat_stream(
    req: ChatRequest,
    user: AuthUser = Depends(get_current_user),
):
    user_id = user.user_id
    # 1. Fail-fast Atomic Redis Lua Rate Limit & Token Pre-Reserve Gate (off event loop)
    quota_check = await asyncio.to_thread(_check_rate_and_quota, user_id)
    if not quota_check.get("allowed", True):
        raise HTTPException(status_code=429, detail=quota_check.get("reason", "Too Many Requests"))
    reserved_tokens = int(quota_check.get("reservedTokens", 0))
    quota_date = quota_check.get("quotaDate") or date.today().isoformat()

    trace_id = get_current_trace_id()
    t_start = time.perf_counter()

    effective_mode: ChatMode = "LESSON_SUMMARY" if (req.mode == "LESSON_SUMMARY" or req.action == "SUMMARY") else req.mode
    display_query = (req.query or "").strip() or DEFAULT_ACTION_QUERIES.get(req.action, "请解答当前问题")
    selected_text = (req.selectedText or "").strip()

    # 2. Parallel load: ensure conversation + load learner context simultaneously
    conv_id, learner = await asyncio.gather(
        asyncio.to_thread(
            _ensure_conversation,
            user_id,
            req.conversationId,
            req.courseId,
            req.lessonId,
            display_query,
        ),
        asyncio.to_thread(
            load_learner_context,
            user_id,
            req.courseId,
            req.lessonId,
        ),
    )

    # Load history only when continuing an existing conversation and the channel uses history
    history: List[Dict[str, str]] = []
    if req.conversationId is not None and conv_id == req.conversationId and effective_mode != "LESSON_SUMMARY":
        history = await asyncio.to_thread(_load_history, conv_id)

    # Persist user message concurrently with channel execution (0ms added latency, strict ordering before assistant msg)
    save_user_task = asyncio.create_task(
        asyncio.to_thread(_save_message, conv_id, "user", display_query, selected_text=selected_text)
    )

    # =========================================================================
    # CHANNEL L0: LESSON_SUMMARY (Direct Markdown + Redis Content-Hash Cache)
    # Zero embedding, zero HNSW/GIN retrieval, zero Cross-Encoder reranking
    # =========================================================================
    if effective_mode == "LESSON_SUMMARY":
        target_lesson_id = req.lessonId or learner.current_lesson_id
        t_l0 = time.perf_counter()
        lesson_data = (
            await asyncio.to_thread(_load_lesson_for_summary, target_lesson_id, learner.purchased_course_ids)
            if target_lesson_id
            else {"found": False, "allowed": False}
        )

        cache_key: Optional[str] = None
        cached_summary: Optional[str] = None
        truncation = None
        if lesson_data.get("allowed"):
            truncation = build_truncation_notice(
                lesson_data["markdown"], SUMMARY_MAX_CHARS, scene_label="摘要"
            )
            cache_key = _summary_cache_key(
                lesson_data["lesson_id"], lesson_data["markdown"], display_query
            )
            cached_summary = await asyncio.to_thread(_get_cached_summary, cache_key)

        retrieval_ms = int((time.perf_counter() - t_l0) * 1000)
        channel_name = "L0_CACHE" if cached_summary else "L0_DIRECT"
        should_refuse = not lesson_data.get("allowed", False)

        sources = (
            [
                {
                    "index": 1,
                    "courseId": lesson_data["course_id"],
                    "courseTitle": lesson_data["course_title"],
                    "lessonId": lesson_data["lesson_id"],
                    "lessonTitle": lesson_data["lesson_title"],
                    "sectionTitle": lesson_data["lesson_title"],
                    "isFree": lesson_data["is_free"],
                    "sourceType": "COURSE",
                    "isPrivateNote": False,
                    "windowExpanded": False,
                    "snippet": lesson_data["markdown"][:160].replace("\n", " ").strip(),
                    "boosted": False,
                }
            ]
            if not should_refuse
            else []
        )

        trace_payload = {
            "mode": "lesson_direct",
            "channel": channel_name,
            "cacheHit": bool(cached_summary),
            "intent": "SUMMARY",
            "intentSource": "explicit_action",
            "originalQuery": display_query,
            "rewrittenQuery": display_query,
            "didRewrite": False,
            "rewriteMs": 0,
            "historyTurns": 0,
            "sqlPermissionFilter": f"lesson_direct(id={target_lesson_id}, course_id IN {learner.purchased_course_ids} OR is_free=true)",
            "tokenizedKeywords": [],
            "vectorHitCount": 0,
            "keywordHitCount": 0,
            "maxVecSim": 1.0 if not should_refuse else 0.0,
            "maxKwScore": 0.0,
            "maxRerankScore": None,
            "rerankerBackend": "bypassed_l0",
            "rerankMs": 0,
            "refusalThreshold": {
                "minVecSim": settings.min_vector_similarity,
                "minKwScore": settings.min_keyword_score,
                "minRerankScore": None,
                "triggered": should_refuse,
            },
            "retrievalMs": retrieval_ms,
            "truncated": bool(truncation),
            "truncationNotice": truncation["message"] if truncation else None,
            "candidates": [],
        }

        context_meta = {
            "traceId": trace_id,
            "conversationId": conv_id,
            "rewrittenQuery": None,
            "intent": "SUMMARY",
            "intentSource": "explicit_action",
            "channel": channel_name,
            "cacheHit": bool(cached_summary),
            "truncationNotice": truncation["message"] if truncation else None,
            "purchasedCourseIds": learner.purchased_course_ids,
            "currentCourseTitle": learner.current_course_title,
            "currentLessonId": learner.current_lesson_id,
            "currentLessonTitle": learner.current_lesson_title,
            "readPercent": learner.read_percent,
            "activeHeading": learner.active_heading,
            "snapshotSource": learner.snapshot_source,
            "retrievalMs": retrieval_ms,
        }

        await save_user_task

        async def l0_event_generator():
            yield _sse("meta", context_meta)
            yield _sse("trace", {"trace": trace_payload})

            if should_refuse:
                reason = (
                    "当前账号尚未购买该付费专栏，无法总结本节讲义；你可以先阅读免费试读章节，或模拟解锁当前专栏后再试。"
                    if lesson_data.get("found")
                    else "未定位到可总结的课程小节，请先打开具体小节后再点击「总结本节」。"
                )
                ttft_ms = int((time.perf_counter() - t_start) * 1000)
                yield _sse("refused", {"message": reason, "hasPurchases": len(learner.purchased_course_ids) > 0})
                yield _sse("done", {"traceId": trace_id, "conversationId": conv_id, "retrievalMs": retrieval_ms, "ttftMs": ttft_ms, "channel": channel_name})
                _spawn_bg_task(
                    asyncio.to_thread(
                        _persist_turn_outcome,
                        user_id, conv_id, trace_id, display_query, display_query, "SUMMARY",
                        target_lesson_id, [], retrieval_ms, 0, 0, 0, reserved_tokens,
                        reason, [], trace_payload, True, None,
                    )
                )
                return

            yield _sse("sources", {"sources": sources})

            if cached_summary:
                ttft_ms = int((time.perf_counter() - t_start) * 1000)
                yield _sse("delta", {"content": cached_summary})
                yield _sse(
                    "done",
                    {
                        "traceId": trace_id,
                        "conversationId": conv_id,
                        "retrievalMs": retrieval_ms,
                        "ttftMs": ttft_ms,
                        "promptTokens": 0,
                        "completionTokens": 0,
                        "promptCacheHitTokens": 0,
                        "channel": channel_name,
                        "cacheHit": True,
                    },
                )
                _spawn_bg_task(
                    asyncio.to_thread(
                        _persist_turn_outcome,
                        user_id, conv_id, trace_id, display_query, display_query, "SUMMARY",
                        lesson_data["lesson_id"], [lesson_data["lesson_id"]], retrieval_ms, ttft_ms,
                        0, 0, reserved_tokens, cached_summary, sources, trace_payload, False, None,
                    )
                )
                return

            ttft_ms = 0
            prompt_tokens = 0
            completion_tokens = 0
            cache_hit_tokens = 0
            received_usage = False
            full_answer: List[str] = []
            try:
                async for item in stream_lesson_summary(
                    course_title=lesson_data["course_title"],
                    lesson_title=lesson_data["lesson_title"],
                    lesson_markdown=lesson_data["markdown"],
                    query=display_query,
                ):
                    if item["type"] == "delta":
                        if ttft_ms == 0:
                            ttft_ms = int((time.perf_counter() - t_start) * 1000)
                        full_answer.append(item["content"])
                        yield _sse("delta", {"content": item["content"]})
                    elif item["type"] == "usage":
                        received_usage = True
                        prompt_tokens = item["prompt_tokens"]
                        completion_tokens = item["completion_tokens"]
                        cache_hit_tokens = item.get("cache_hit_tokens", 0)
                if not "".join(full_answer).strip():
                    raise ValueError("Empty generation")
            except (asyncio.CancelledError, GeneratorExit):
                usage_missing = bool(full_answer) and not received_usage
                _spawn_bg_task(asyncio.to_thread(
                    _settle_token_usage, user_id, prompt_tokens + completion_tokens, reserved_tokens,
                    quota_date=quota_date, usage_missing=usage_missing,
                ))
                _spawn_bg_task(asyncio.to_thread(
                    _log_query,
                    trace_id, user_id, display_query, display_query, "SUMMARY",
                    lesson_data["lesson_id"], [lesson_data["lesson_id"]], retrieval_ms, ttft_ms,
                    prompt_tokens, completion_tokens, False,
                    "PENDING_RECONCILE" if usage_missing else "SETTLED", "CANCELLED",
                ))
                raise
            except Exception as exc:
                logger.exception("L0 DeepSeek summary streaming failed: %s", exc)
                stream_status = "interrupted" if full_answer else "failed"
                usage_missing = bool(full_answer) and not received_usage
                await asyncio.to_thread(
                    _settle_token_usage, user_id, prompt_tokens + completion_tokens, reserved_tokens,
                    quota_date=quota_date, usage_missing=usage_missing,
                )
                yield _sse(
                    "error",
                    {
                        "message": "摘要生成中途中断，未写入缓存，请点击重试。" if stream_status == "interrupted" else "摘要生成失败，请重新尝试。",
                        "status": stream_status,
                        "retryable": True,
                    },
                )
                return

            answer_text = "".join(full_answer)
            usage_missing = not received_usage
            trace_payload["promptCacheHitTokens"] = cache_hit_tokens
            trace_payload["usageReconcileStatus"] = "PENDING_RECONCILE" if usage_missing else "SETTLED"
            yield _sse(
                "done",
                {
                    "status": "completed",
                    "traceId": trace_id,
                    "conversationId": conv_id,
                    "retrievalMs": retrieval_ms,
                    "ttftMs": ttft_ms,
                    "promptTokens": prompt_tokens,
                    "completionTokens": completion_tokens,
                    "promptCacheHitTokens": cache_hit_tokens,
                    "usageReconcileStatus": "PENDING_RECONCILE" if usage_missing else "SETTLED",
                    "channel": channel_name,
                    "cacheHit": False,
                },
            )
            _spawn_bg_task(
                asyncio.to_thread(
                    _persist_turn_outcome,
                    user_id, conv_id, trace_id, display_query, display_query, "SUMMARY",
                    lesson_data["lesson_id"], [lesson_data["lesson_id"]], retrieval_ms, ttft_ms,
                    prompt_tokens, completion_tokens, reserved_tokens, answer_text, sources,
                    trace_payload, False, cache_key, quota_date, usage_missing, "COMPLETED",
                )
            )

        return StreamingResponse(
            l0_event_generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # =========================================================================
    # CHANNEL L1 (SELECTION_ACTION) & CHANNEL L2 (FREE_CHAT)
    # =========================================================================
    explicit_action = req.action if req.action in EXPLICIT_INTENT_ACTIONS else None

    if effective_mode == "SELECTION_ACTION":
        # L1 fast-path: explicit selection action skips LLM query rewrite (0ms)
        channel_name = "L1_SELECTION"
        intent = explicit_action or "EXPLAIN_SIMPLE"
        intent_source = "explicit_action"
        effective_query = display_query
        rewrite_res = {
            "rewrittenQuery": display_query,
            "intent": intent,
            "intentSource": intent_source,
            "didRewrite": False,
            "rewriteMs": 0,
        }
    else:
        # L2 full RAG: tighten rewrite trigger; explicit action still overrides guessed intent
        channel_name = "L2_RAG"
        rewrite_res = await rewrite_query_and_route(
            query=display_query,
            history=history,
            current_lesson_title=learner.current_lesson_title,
            selected_text=selected_text,
        )
        effective_query = rewrite_res["rewrittenQuery"]
        if explicit_action:
            intent = explicit_action
            intent_source = "explicit_action"
        else:
            intent = rewrite_res["intent"]
            intent_source = rewrite_res.get("intentSource", "heuristic")

    profile = get_action_profile(intent)

    # Run hybrid retrieval (Embedding + PG + ONNX Reranker) off the async event loop
    retrieval = await asyncio.to_thread(
        hybrid_retrieve,
        effective_query,
        learner,
        selected_text or None,
        profile["top_k"],
        "hybrid_rrf_boost",
        profile["window_radius"],
        profile["rerank_top_n"],
    )

    # Ensure user message write completed before assistant message can ever be saved
    await save_user_task

    chunks = retrieval["chunks"]
    retrieval_ms = retrieval["retrievalMs"]
    should_refuse = retrieval["shouldRefuse"] or (
        intent == "OUT_OF_SCOPE" and explicit_action is None and retrieval["maxVecSim"] < 0.55
    )

    trace_payload = {
        **retrieval["trace"],
        "channel": channel_name,
        "cacheHit": False,
        "originalQuery": display_query,
        "rewrittenQuery": effective_query,
        "didRewrite": rewrite_res["didRewrite"],
        "rewriteMs": rewrite_res["rewriteMs"],
        "intent": intent,
        "intentSource": intent_source,
        "historyTurns": min(len(history) // 2, profile["history_turns"]),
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
            "windowExpanded": bool(ch.get("window_expanded")),
            "snippet": ch["content"].split("\n", 1)[-1][:160].strip(),
            "boosted": float(ch["boost"]) > 1.0,
            "boostReason": ("note" if ch.get("owner_user_id") is not None else "lesson" if ch["lesson_id"] == learner.current_lesson_id else "course") if float(ch["boost"]) > 1.0 else None,
        }
        for idx, ch in enumerate(chunks, start=1)
    ]

    context_meta = {
        "traceId": trace_id,
        "conversationId": conv_id,
        "rewrittenQuery": effective_query if rewrite_res["didRewrite"] else None,
        "intent": intent,
        "intentSource": intent_source,
        "channel": channel_name,
        "cacheHit": False,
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
            ttft_ms = int((time.perf_counter() - t_start) * 1000)
            yield _sse("refused", {"message": reason, "hasPurchases": len(learner.purchased_course_ids) > 0})
            yield _sse("done", {"traceId": trace_id, "conversationId": conv_id, "retrievalMs": retrieval_ms, "ttftMs": ttft_ms, "channel": channel_name})
            _spawn_bg_task(
                asyncio.to_thread(
                    _persist_turn_outcome,
                    user_id, conv_id, trace_id, display_query, effective_query, intent,
                    learner.current_lesson_id, [], retrieval_ms, 0, 0, 0, reserved_tokens,
                    reason, [], trace_payload, True, None,
                )
            )
            return

        yield _sse("sources", {"sources": sources})

        rewrite_usage = rewrite_res.get("usage") or {}
        rewrite_prompt_tokens = int(rewrite_usage.get("promptTokens", 0) or 0)
        rewrite_completion_tokens = int(rewrite_usage.get("completionTokens", 0) or 0)
        rewrite_usage_missing = bool(rewrite_usage.get("usageMissing", False))
        ttft_ms = 0
        prompt_tokens = rewrite_prompt_tokens
        completion_tokens = rewrite_completion_tokens
        cache_hit_tokens = 0
        received_usage = False
        full_answer: List[str] = []
        try:
            async for item in stream_deepseek_answer(
                learner=learner,
                chunks=chunks,
                query=display_query,
                history=history,
                selected_text=selected_text or None,
                intent=intent,
            ):
                if item["type"] == "delta":
                    if ttft_ms == 0:
                        ttft_ms = int((time.perf_counter() - t_start) * 1000)
                    full_answer.append(item["content"])
                    yield _sse("delta", {"content": item["content"]})
                elif item["type"] == "usage":
                    received_usage = True
                    prompt_tokens = rewrite_prompt_tokens + item["prompt_tokens"]
                    completion_tokens = rewrite_completion_tokens + item["completion_tokens"]
                    cache_hit_tokens = item.get("cache_hit_tokens", 0)
            if not "".join(full_answer).strip():
                raise ValueError("Empty generation")
        except (asyncio.CancelledError, GeneratorExit):
            usage_missing = rewrite_usage_missing or (bool(full_answer) and not received_usage)
            _spawn_bg_task(asyncio.to_thread(
                _settle_token_usage, user_id, prompt_tokens + completion_tokens, reserved_tokens,
                quota_date=quota_date, usage_missing=usage_missing,
            ))
            raise
        except Exception as exc:
            logger.exception("DeepSeek streaming failed: %s", exc)
            stream_status = "interrupted" if full_answer else "failed"
            usage_missing = rewrite_usage_missing or (bool(full_answer) and not received_usage)
            await asyncio.to_thread(
                _settle_token_usage, user_id, prompt_tokens + completion_tokens, reserved_tokens,
                quota_date=quota_date, usage_missing=usage_missing,
            )
            yield _sse(
                "error",
                {
                    "message": "回答生成中途中断，请重新尝试。" if stream_status == "interrupted" else "回答生成失败，请重新尝试。",
                    "status": stream_status,
                    "retryable": True,
                },
            )
            return

        answer_text = "".join(full_answer)
        usage_missing = rewrite_usage_missing or (not received_usage)
        trace_payload["promptCacheHitTokens"] = cache_hit_tokens
        trace_payload["usageReconcileStatus"] = "PENDING_RECONCILE" if usage_missing else "SETTLED"
        hit_lesson_ids = list({int(c["lesson_id"]) for c in chunks})
        yield _sse(
            "done",
            {
                "status": "completed",
                "traceId": trace_id,
                "conversationId": conv_id,
                "retrievalMs": retrieval_ms,
                "ttftMs": ttft_ms,
                "promptTokens": prompt_tokens,
                "completionTokens": completion_tokens,
                "promptCacheHitTokens": cache_hit_tokens,
                "usageReconcileStatus": "PENDING_RECONCILE" if usage_missing else "SETTLED",
                "channel": channel_name,
                "cacheHit": False,
            },
        )
        _spawn_bg_task(
            asyncio.to_thread(
                _persist_turn_outcome,
                user_id, conv_id, trace_id, display_query, effective_query, intent,
                learner.current_lesson_id, hit_lesson_ids, retrieval_ms, ttft_ms,
                prompt_tokens, completion_tokens, reserved_tokens, answer_text,
                sources, trace_payload, False, None, quota_date, usage_missing, "COMPLETED",
            )
        )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/ai/tutor/quiz/generate")
async def api_generate_quiz(
    req: QuizGenerateRequest,
    user: AuthUser = Depends(get_current_user),
):
    quota_check = await asyncio.to_thread(_check_rate_and_quota, user.user_id, ESTIMATED_RESERVE_TOKENS)
    if not quota_check.get("allowed", True):
        raise HTTPException(status_code=429, detail=quota_check.get("reason", "Too Many Requests"))
    reserved_tokens = int(quota_check.get("reservedTokens", 0))
    quota_date = quota_check.get("quotaDate") or date.today().isoformat()
    try:
        result = await generate_lesson_quiz(user.user_id, req.courseId, req.lessonId)
        usage = result.get("usage") or {}
        actual = int(usage.get("promptTokens", 0) or 0) + int(usage.get("completionTokens", 0) or 0)
        reconcile = await asyncio.to_thread(
            _settle_token_usage,
            user.user_id,
            actual,
            reserved_tokens,
            quota_date=quota_date,
            usage_missing=bool(usage.get("usageMissing", False)),
        )
        result["usageReconcileStatus"] = reconcile
        return result
    except PermissionError as exc:
        await asyncio.to_thread(_settle_token_usage, user.user_id, 0, reserved_tokens, quota_date=quota_date)
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        await asyncio.to_thread(_settle_token_usage, user.user_id, 0, reserved_tokens, quota_date=quota_date)
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        await asyncio.to_thread(_settle_token_usage, user.user_id, 0, reserved_tokens, quota_date=quota_date)
        logger.exception("Quiz generation failed: %s", exc)
        raise HTTPException(status_code=500, detail="出题失败，请稍后重试")


@app.post("/ai/tutor/quiz/grade")
async def api_grade_quiz(
    req: QuizGradeRequest,
    user: AuthUser = Depends(get_current_user),
):
    has_short_answers = any(
        q.get("type") != "SINGLE_CHOICE" and bool((req.answers.get(str(q.get("id"))) or "").strip())
        for q in req.questions
    )
    reserved_tokens = 0
    quota_date = date.today().isoformat()
    if has_short_answers:
        quota_check = await asyncio.to_thread(_check_rate_and_quota, user.user_id, 300)
        if not quota_check.get("allowed", True):
            raise HTTPException(status_code=429, detail=quota_check.get("reason", "Too Many Requests"))
        reserved_tokens = int(quota_check.get("reservedTokens", 0))
        quota_date = quota_check.get("quotaDate") or quota_date
    try:
        result = await grade_lesson_quiz(req.questions, req.answers)
        if has_short_answers:
            usage = result.get("usage") or {}
            actual = int(usage.get("promptTokens", 0) or 0) + int(usage.get("completionTokens", 0) or 0)
            reconcile = await asyncio.to_thread(
                _settle_token_usage,
                user.user_id,
                actual,
                reserved_tokens,
                quota_date=quota_date,
                usage_missing=bool(usage.get("usageMissing", False)),
            )
            result["usageReconcileStatus"] = reconcile
        return result
    except Exception:
        if has_short_answers:
            await asyncio.to_thread(_settle_token_usage, user.user_id, 0, reserved_tokens, quota_date=quota_date)
        raise


@app.post("/internal/rag/sync/{lesson_id}")
def manual_sync_lesson(
    lesson_id: int,
    force: bool = True,
    admin: AuthUser = Depends(require_admin),
):
    return sync_lesson(lesson_id, force=force)


@app.post("/internal/rag/sync-all")
def manual_sync_all(
    force: bool = False,
    admin: AuthUser = Depends(require_admin),
):
    return sync_all_lessons(force=force)


@app.post("/internal/rag/eval/run")
def api_run_eval(
    includeJudge: bool = False,
    judgeSampleSize: int = 6,
    admin: AuthUser = Depends(require_admin),
):
    return run_full_evaluation(
        include_judge=includeJudge,
        judge_sample_size=max(1, min(12, judgeSampleSize)),
    )


@app.post("/internal/rag/eval/ablation")
def api_run_rerank_ablation(
    split: str = "dev",
    admin: AuthUser = Depends(require_admin),
):
    return run_rerank_ablation(split=split if split in ("dev", "holdout") else "dev")


@app.post("/internal/rag/eval/e2e")
def api_run_e2e_check(admin: AuthUser = Depends(require_admin)):
    return run_e2e_pipeline_check()


@app.get("/internal/rag/eval/latest")
def api_latest_eval(admin: AuthUser = Depends(require_admin)):
    return get_latest_evaluation() or {"empty": True}


@app.get("/internal/rag/stats")
def rag_stats(admin: AuthUser = Depends(require_admin)):
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT c.id AS course_id, c.title AS course_title,
                       COUNT(DISTINCT l.id) AS lesson_count,
                       COUNT(DISTINCT k.id) AS chunk_count,
                       MAX(k.updated_at) AS last_synced_at
                FROM courses c
                LEFT JOIN lessons l ON l.course_id = c.id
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
        "totalChunks": sum(int(r["chunk_count"]) for r in by_course),
        "privateNoteChunks": private_chunks,
        "courses": [
            {
                "courseId": int(r["course_id"]),
                "courseTitle": r["course_title"],
                "lessonCount": int(r["lesson_count"]),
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
