import json
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.core.auth import AuthUser, get_current_user
from app.main import app
from app.rag.llm import (
    ACTION_PROFILES,
    BASE_SYSTEM_RULES,
    SYSTEM_PROMPTS,
    build_rag_messages,
    get_action_profile,
    get_system_prompt,
)
from app.rag.query_rewrite import _heuristic_intent, should_trigger_llm_rewrite
from app.rag.retriever import LearnerContext


def test_static_prefix_system_prompt_is_constant_and_dynamic_context_is_in_user_turn():
    learner_a = LearnerContext(
        user_id=1001,
        purchased_course_titles=["Redis 实战"],
        current_course_title="Redis 实战",
        current_lesson_title="第 1 节",
        read_percent=15,
        active_heading="基础概念",
    )
    learner_b = LearnerContext(
        user_id=1003,
        purchased_course_titles=["Redis 实战", "RabbitMQ 实战"],
        current_course_title="RabbitMQ 实战",
        current_lesson_title="第 3 节",
        read_percent=92,
        active_heading="死信队列",
    )
    chunks = [
        {
            "lesson_id": 101,
            "course_title": "Redis 实战",
            "lesson_title": "第 1 节",
            "section_title": "IO 多路复用",
            "content": "Redis 使用 epoll 实现单线程高并发。",
        }
    ]
    msgs_a = build_rag_messages(learner_a, chunks, "为什么快？", intent="CODE_EXPLAIN")
    msgs_b = build_rag_messages(learner_b, chunks, "为什么快？", intent="CODE_EXPLAIN")

    # Byte-identical static system prefix across different learners => maximizes KV-cache hit rate
    assert msgs_a[0]["role"] == "system"
    assert msgs_a[0]["content"] == msgs_b[0]["content"] == get_system_prompt("CODE_EXPLAIN")
    assert msgs_a[0]["content"].startswith(BASE_SYSTEM_RULES)

    # Dynamic learner state & chunks must live in the final user message, never polluting system prefix
    assert "刚开始阅读" in msgs_a[-1]["content"]
    assert "已读完" in msgs_b[-1]["content"]
    assert "Redis 使用 epoll" in msgs_a[-1]["content"]
    assert "Redis 实战" not in msgs_a[0]["content"]

    # Unknown intent falls back safely to GENERAL base rules
    assert get_system_prompt("UNKNOWN_INTENT") == SYSTEM_PROMPTS["GENERAL"] == BASE_SYSTEM_RULES


def test_action_profiles_allocate_leaner_budgets_for_fast_paths():
    assert get_action_profile("SUMMARY")["top_k"] == 0
    assert get_action_profile("CODE_EXPLAIN")["top_k"] < ACTION_PROFILES["GENERAL"]["top_k"]
    assert get_action_profile("EXPLAIN_SIMPLE")["rerank_top_n"] < ACTION_PROFILES["GENERAL"]["rerank_top_n"]
    assert get_action_profile("CODE_EXPLAIN")["temperature"] < get_action_profile("EXPLAIN_SIMPLE")["temperature"]


def test_rewrite_trigger_skips_self_contained_followup_and_falls_back_to_general():
    history = [
        {"role": "user", "content": "Redis 为什么单线程还快？"},
        {"role": "assistant", "content": "因为纯内存操作与 IO 多路复用。"},
    ]
    # Long self-contained follow-up without anaphora should NOT trigger expensive LLM rewrite
    assert should_trigger_llm_rewrite("RabbitMQ 死信队列在什么条件下触发路由？", history) is False
    # Anaphora or very short follow-up MUST trigger LLM rewrite
    assert should_trigger_llm_rewrite("那它怎么处理慢查询？", history) is True
    assert should_trigger_llm_rewrite("再举个例子", history) is True
    # Composite/neutral question falls back to GENERAL
    assert _heuristic_intent("帮我看看 Redis 和 MQ 结合业务场景怎么落地") == "GENERAL"
    assert _heuristic_intent("这段 Lua 脚本怎么写的") == "CODE_EXPLAIN"
    assert _heuristic_intent("面试官怎么追问这个知识点") == "INTERVIEW_QA"


def _parse_sse_events(body: str):
    events = []
    for block in body.strip().split("\n\n"):
        ev_type = None
        data = None
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_type = line[6:].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())
        if ev_type:
            events.append((ev_type, data))
    return events


def test_l0_lesson_summary_hits_redis_cache_without_retrieval_or_llm():
    app.dependency_overrides[get_current_user] = lambda: AuthUser(user_id=1003, username="vip", display_name="VIP", role="USER")
    try:
        client = TestClient(app)
        with (
            patch("app.main._check_rate_and_quota", return_value={"allowed": True, "reservedTokens": 500}),
            patch("app.main._ensure_conversation", return_value=77),
            patch("app.main._save_message"),
            patch("app.main._persist_turn_outcome"),
            patch(
                "app.main.load_learner_context",
                return_value=LearnerContext(user_id=1003, purchased_course_ids=[1], current_lesson_id=103),
            ),
            patch(
                "app.main._load_lesson_for_summary",
                return_value={
                    "found": True,
                    "allowed": True,
                    "lesson_id": 103,
                    "course_id": 1,
                    "course_title": "Redis 实战",
                    "lesson_title": "延迟队列兜底",
                    "is_free": False,
                    "markdown": "# 延迟队列\n使用 RDelayedQueue + XXL-JOB 兜底。",
                },
            ),
            patch("app.main._get_cached_summary", return_value="## 核心要点\n- 延迟队列与 XXL-JOB 兜底 [1]"),
            patch("app.main.hybrid_retrieve") as mock_retrieve,
            patch("app.main.rewrite_query_and_route", new_callable=AsyncMock) as mock_rewrite,
        ):
            resp = client.post(
                "/ai/tutor/chat/stream",
                json={"mode": "LESSON_SUMMARY", "action": "SUMMARY", "courseId": 1, "lessonId": 103, "query": ""},
            )

        assert resp.status_code == 200
        mock_retrieve.assert_not_called()
        mock_rewrite.assert_not_called()

        events = dict(_parse_sse_events(resp.text))
        assert events["meta"]["channel"] == "L0_CACHE"
        assert events["meta"]["cacheHit"] is True
        assert "XXL-JOB" in events["delta"]["content"]
        assert events["done"]["promptTokens"] == 0
    finally:
        app.dependency_overrides.clear()


def test_l1_selection_action_bypasses_rewrite_and_uses_lean_retrieval_budget():
    app.dependency_overrides[get_current_user] = lambda: AuthUser(user_id=1003, username="vip", display_name="VIP", role="USER")
    try:
        client = TestClient(app)

        async def fake_stream(**kwargs):
            yield {"type": "delta", "content": "逐行拆解结果 [1]"}
            yield {"type": "usage", "prompt_tokens": 220, "completion_tokens": 60, "cache_hit_tokens": 180}

        fake_retrieval = {
            "chunks": [
                {
                    "course_id": 1,
                    "course_title": "Redis 实战",
                    "lesson_id": 104,
                    "lesson_title": "Redisson 分布式锁",
                    "section_title": "Lua 加锁脚本",
                    "is_free": False,
                    "source_type": "COURSE",
                    "content": "Lua 保证原子性",
                    "boost": 1.15,
                }
            ],
            "retrievalMs": 18,
            "maxVecSim": 0.85,
            "maxKwScore": 0.4,
            "maxRerankScore": 0.91,
            "shouldRefuse": False,
            "trace": {
                "mode": "hybrid_rrf_boost",
                "sqlPermissionFilter": "public UNION private",
                "tokenizedKeywords": ["Lua"],
                "vectorHitCount": 3,
                "keywordHitCount": 2,
                "maxVecSim": 0.85,
                "maxKwScore": 0.4,
                "refusalThreshold": {"minVecSim": 0.46, "minKwScore": 0.04, "triggered": False},
                "retrievalMs": 18,
                "candidates": [],
            },
        }

        with (
            patch("app.main._check_rate_and_quota", return_value={"allowed": True, "reservedTokens": 500}),
            patch("app.main._ensure_conversation", return_value=88),
            patch("app.main._save_message"),
            patch("app.main._persist_turn_outcome"),
            patch(
                "app.main.load_learner_context",
                return_value=LearnerContext(user_id=1003, purchased_course_ids=[1], current_lesson_id=104),
            ),
            patch("app.main.rewrite_query_and_route", new_callable=AsyncMock) as mock_rewrite,
            patch("app.main.hybrid_retrieve", return_value=fake_retrieval) as mock_retrieve,
            patch("app.main.stream_deepseek_answer", side_effect=fake_stream),
        ):
            resp = client.post(
                "/ai/tutor/chat/stream",
                json={
                    "mode": "SELECTION_ACTION",
                    "action": "CODE_EXPLAIN",
                    "courseId": 1,
                    "lessonId": 104,
                    "selectedText": "if redis.call('exists', KEYS[1]) == 0 then ...",
                    "query": "逐行讲代码",
                },
            )

        assert resp.status_code == 200
        mock_rewrite.assert_not_called()
        # Verify lean compute budget passed to hybrid_retrieve: top_k=3, window_radius=1, rerank_top_n=6
        args = mock_retrieve.call_args[0]
        assert args[3] == 3
        assert args[5] == 1
        assert args[6] == 6

        events = dict(_parse_sse_events(resp.text))
        assert events["meta"]["channel"] == "L1_SELECTION"
        assert events["meta"]["intent"] == "CODE_EXPLAIN"
        assert events["meta"]["intentSource"] == "explicit_action"
        assert events["done"]["promptCacheHitTokens"] == 180
    finally:
        app.dependency_overrides.clear()
