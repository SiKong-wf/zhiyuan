import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from app import main
from app.core.auth import AuthUser, get_current_user
from app.rag.llm import SUMMARY_MAX_CHARS, build_truncation_notice
from app.rag.quiz import QUIZ_MAX_CHARS


def test_cross_day_token_settlement_uses_reservation_quota_date():
    eval_calls = []

    class FakeRedis:
        def eval(self, script, numkeys, key, *args):
            eval_calls.append((key, args))
            return 350

    with patch("app.main.get_redis_client", return_value=FakeRedis()):
        status = main._settle_token_usage(
            user_id=1002,
            actual_tokens=350,
            reserved_tokens=500,
            quota_date="2026-12-16",
        )

    assert status == "SETTLED"
    assert len(eval_calls) == 1
    assert eval_calls[0][0] == "zhiyuan:quota:tokens:2026-12-16:1002"
    assert eval_calls[0][1][0] == -150  # refunds unused 150 tokens to reservation day!


def test_missing_usage_marks_pending_reconcile_without_zeroing_reserve():
    fake_redis = MagicMock()
    with patch("app.main.get_redis_client", return_value=fake_redis):
        status = main._settle_token_usage(
            user_id=1002,
            actual_tokens=0,
            reserved_tokens=500,
            quota_date="2026-12-16",
            usage_missing=True,
        )

    assert status == "PENDING_RECONCILE"
    fake_redis.eval.assert_not_called()


def test_quiz_generate_failure_refunds_reserved_tokens():
    main.app.dependency_overrides[get_current_user] = lambda: AuthUser(
        user_id=1002, username="guest", display_name="访客", role="USER"
    )
    try:
        client = TestClient(main.app)
        with (
            patch(
                "app.main._check_rate_and_quota",
                return_value={"allowed": True, "reservedTokens": 500, "quotaDate": "2026-12-16"},
            ),
            patch("app.main.generate_lesson_quiz", new_callable=AsyncMock, side_effect=RuntimeError("LLM timeout")),
            patch("app.main._settle_token_usage") as mock_settle,
        ):
            resp = client.post("/ai/tutor/quiz/generate", json={"courseId": 1, "lessonId": 101})

        assert resp.status_code == 500
        mock_settle.assert_called_once_with(1002, 0, 500, quota_date="2026-12-16")
    finally:
        main.app.dependency_overrides.clear()


def test_quiz_grade_enforces_quota_and_settles_short_answer_usage():
    main.app.dependency_overrides[get_current_user] = lambda: AuthUser(
        user_id=1002, username="guest", display_name="访客", role="USER"
    )
    try:
        client = TestClient(main.app)
        # 1. Quota exhausted -> HTTP 429
        with patch(
            "app.main._check_rate_and_quota",
            return_value={"allowed": False, "reservedTokens": 0, "reason": "今日 AI 助教 Token 配额已用尽"},
        ):
            resp429 = client.post(
                "/ai/tutor/quiz/grade",
                json={
                    "questions": [{"id": 1, "type": "SHORT_ANSWER", "question": "Q", "answer": "A"}],
                    "answers": {"1": "我的答案"},
                },
            )
        assert resp429.status_code == 429

        # 2. Quota allowed -> settles actual usage against reservation quotaDate
        with (
            patch(
                "app.main._check_rate_and_quota",
                return_value={"allowed": True, "reservedTokens": 300, "quotaDate": "2026-12-16"},
            ),
            patch(
                "app.main.grade_lesson_quiz",
                new_callable=AsyncMock,
                return_value={
                    "status": "GRADED",
                    "pendingCount": 0,
                    "score": 1,
                    "total": 1,
                    "accuracyPercent": 100,
                    "results": [],
                    "usage": {"promptTokens": 120, "completionTokens": 45, "usageMissing": False},
                },
            ),
            patch("app.main._settle_token_usage", return_value="SETTLED") as mock_settle,
        ):
            resp200 = client.post(
                "/ai/tutor/quiz/grade",
                json={
                    "questions": [{"id": 1, "type": "SHORT_ANSWER", "question": "Q", "answer": "A"}],
                    "answers": {"1": "我的答案"},
                },
            )
        assert resp200.status_code == 200
        assert resp200.json()["usageReconcileStatus"] == "SETTLED"
        mock_settle.assert_called_once_with(
            1002, 165, 300, quota_date="2026-12-16", usage_missing=False
        )
    finally:
        main.app.dependency_overrides.clear()


def test_long_document_truncation_notices_for_summary_and_quiz():
    short_notice = build_truncation_notice("短讲义", SUMMARY_MAX_CHARS, "摘要")
    assert short_notice is None

    long_summary = build_truncation_notice("a" * (SUMMARY_MAX_CHARS + 250), SUMMARY_MAX_CHARS, "摘要")
    assert long_summary is not None
    assert long_summary["truncated"] is True
    assert long_summary["originalChars"] == SUMMARY_MAX_CHARS + 250
    assert long_summary["usedChars"] == SUMMARY_MAX_CHARS

    long_quiz = build_truncation_notice("b" * (QUIZ_MAX_CHARS + 100), QUIZ_MAX_CHARS, "出题")
    assert long_quiz is not None
    assert long_quiz["usedChars"] == QUIZ_MAX_CHARS


def test_interrupted_summary_stream_never_caches_partial_fragment():
    from app.rag.retriever import LearnerContext

    async def partial_response(**kwargs):
        yield {"type": "delta", "content": "partial-fragment"}
        raise TimeoutError("simulated stream interruption")

    async def _run():
        cache = {}
        lesson = {
            "found": True,
            "allowed": True,
            "lesson_id": 103,
            "course_id": 1,
            "course_title": "课程",
            "lesson_title": "小节",
            "markdown": "示例正文",
            "is_free": False,
        }
        user = AuthUser(user_id=1003, username="demo", display_name="测试", role="USER")
        req = main.ChatRequest(mode="LESSON_SUMMARY", action="SUMMARY", courseId=1, lessonId=103)
        with (
            patch.object(main, "_check_rate_and_quota", return_value={"allowed": True, "reservedTokens": 500, "quotaDate": "2026-12-16"}),
            patch.object(main, "_ensure_conversation", return_value=1),
            patch.object(main, "_save_message"),
            patch.object(main, "_log_query"),
            patch.object(
                main,
                "load_learner_context",
                return_value=LearnerContext(user_id=user.user_id, purchased_course_ids=[1], current_lesson_id=103),
            ),
            patch.object(main, "_load_lesson_for_summary", return_value=lesson),
            patch.object(main, "_get_cached_summary", side_effect=cache.get),
            patch.object(main, "_set_cached_summary", side_effect=cache.__setitem__),
            patch.object(main, "stream_lesson_summary", side_effect=partial_response),
            patch.object(main, "_settle_token_usage"),
            patch.object(main.logger, "exception"),
        ):
            for _ in range(2):
                response = await main.tutor_chat_stream(req, user)
                events = [e async for e in response.body_iterator]
                if main._background_tasks:
                    await asyncio.gather(*list(main._background_tasks))
        assert "partial-fragment" not in cache.values()
        assert "L0_CACHE" not in events[0]

    asyncio.run(_run())


def test_short_answer_grading_timeout_marks_pending_without_scoring():
    from app.rag import quiz

    question = {
        "id": 1,
        "type": "SHORT_ANSWER",
        "question": "写出最小的四个质数",
        "answer": "2 3 5 7",
        "explanation": "最小的四个质数是 2、3、5、7",
    }
    with patch.object(quiz, "get_deepseek_async_client", side_effect=TimeoutError("simulated LLM timeout")):
        result = asyncio.run(quiz.grade_lesson_quiz([question], {"1": "abcdefghijkl"}))

    assert result["status"] == "PARTIAL_PENDING"
    assert result["pendingCount"] == 1
    assert result["score"] == 0
    assert result["total"] == 0
    assert result["accuracyPercent"] is None
    assert result["results"][0]["status"] == "PENDING_GRADING"
    assert result["results"][0]["correct"] is None
