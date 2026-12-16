from contextlib import contextmanager
from unittest.mock import MagicMock, patch

from app.rag.evaluator import EVAL_CASES, _eval_strategy, _stratified_sample, parse_judge_json
from app.rag.embedder import Embedder, EmbeddingUnavailableError
from app.rag.retriever import LearnerContext, _rerank_plan, hybrid_retrieve, load_learner_context


def test_parse_judge_json_clamps_scores_and_handles_markdown_fence():
    raw = """```json
    {
      "faithfulness": 1.25,
      "answer_relevancy": 0.88,
      "citation_accuracy": -0.2,
      "has_hallucination": false,
      "rationale": "回答完全基于检索片段 [1] 展开。"
    }
    ```"""
    parsed = parse_judge_json(raw)
    assert parsed is not None
    assert parsed["faithfulness"] == 1.0
    assert parsed["answerRelevancy"] == 0.88
    assert parsed["citationAccuracy"] == 0.0
    assert parsed["hasHallucination"] is False
    assert "检索片段" in parsed["rationale"]

    assert parse_judge_json("not json at all") is None


def test_hybrid_retrieve_enforces_sql_permission_filter_and_refusal_gate():
    captured_sql_params = []

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            captured_sql_params.append((sql, params))

        def fetchall(self):
            # Return empty rows to simulate unpurchased user querying paid-only topic
            return []

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return FakeCursor()

    @contextmanager
    def fake_pg_conn():
        yield FakeConn()

    learner = LearnerContext(user_id=1002, purchased_course_ids=[])
    with (
        patch("app.rag.retriever.get_pg_conn", fake_pg_conn),
        patch("app.rag.retriever.embedder.embed_query", return_value=[0.0] * 512),
        patch("app.rag.retriever.reranker.rerank", return_value=([], 0)),
    ):
        res = hybrid_retrieve("Redisson 看门狗源码", learner, top_k=5, mode="hybrid_rrf_boost")

    # Unpurchased user must pass sentinel [-1] in SQL WHERE k.course_id = ANY(%s) OR k.is_free = TRUE
    pub_queries = [
        (sql, params)
        for sql, params in captured_sql_params
        if "FROM course_knowledge_chunk" in sql and "OR k.is_free = TRUE" in sql
    ]
    assert len(pub_queries) >= 1
    assert [-1] in pub_queries[0][1]

    # Private table must filter strictly by owner_user_id = 1002
    priv_queries = [
        (sql, params)
        for sql, params in captured_sql_params
        if "FROM user_private_chunk" in sql and "WHERE p.owner_user_id = %s" in sql
    ]
    assert len(priv_queries) >= 1
    assert 1002 in priv_queries[0][1]

    # Zero hits must trigger refusal gate
    assert res["shouldRefuse"] is True
    assert res["chunks"] == []


def test_lesson_switch_ignores_stale_redis_snapshot_for_other_lesson():
    class FakeRedis:
        def smembers(self, key):
            return {"1", "2"}

        def hgetall(self, key):
            # User still has stale snapshot for lesson 101 at progress:user:1003,
            # but NO snapshot yet for newly switched lesson 104
            if key == "progress:user:1003":
                return {"course_id": "1", "lesson_id": "101", "read_percent": "99", "active_heading": "旧小节标题"}
            return {}

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self._sql = sql

        def fetchall(self):
            if "SELECT title FROM courses" in self._sql:
                return [{"title": "Redis 实战"}]
            return []

        def fetchone(self):
            if "FROM user_lesson_progress" in self._sql:
                return None  # Lesson 104 not read yet
            if "FROM lessons l" in self._sql:
                return {"lesson_title": "Redisson 分布式锁", "course_id": 1, "course_title": "Redis 实战"}
            return None

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return FakeCursor()

    @contextmanager
    def fake_pg_conn():
        yield FakeConn()

    with (
        patch("app.rag.retriever.get_redis_client", return_value=FakeRedis()),
        patch("app.rag.retriever.get_pg_conn", fake_pg_conn),
    ):
        ctx = load_learner_context(user_id=1003, override_course_id=1, override_lesson_id=104)

    assert ctx.current_lesson_id == 104
    assert ctx.current_lesson_title == "Redisson 分布式锁"
    assert ctx.read_percent == 0
    assert ctx.active_heading == ""


def test_embedder_unavailable_degrades_retrieval_to_keyword_only_without_hash_vectors():
    e = Embedder()
    e._backend = "unavailable"
    e._last_error = "model missing"
    assert e.is_available is False
    try:
        e.embed_query("Redis")
        assert False, "Expected EmbeddingUnavailableError"
    except EmbeddingUnavailableError:
        pass

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self._sql = sql

        def fetchall(self):
            if "FROM course_knowledge_chunk" in self._sql and "ts_rank_cd" in self._sql:
                return [
                    {
                        "id": 1, "course_id": 1, "chapter_id": 1, "lesson_id": 104,
                        "is_free": False, "section_title": "Lua 脚本", "content": "Lua 原子加锁",
                        "chunk_index": 0, "index_version": "BAAI/bge-small-zh-v1.5:v2",
                        "owner_user_id": None, "source_type": "COURSE",
                        "course_title": "Redis 实战", "lesson_title": "Redisson 分布式锁",
                        "kw_score": 0.42,
                    }
                ]
            return []

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return FakeCursor()

    @contextmanager
    def fake_pg_conn():
        yield FakeConn()

    learner = LearnerContext(user_id=1003, purchased_course_ids=[1], current_lesson_id=104)
    with (
        patch("app.rag.retriever.get_pg_conn", fake_pg_conn),
        patch("app.rag.retriever.embedder.embed_query", side_effect=EmbeddingUnavailableError("offline")),
    ):
        res = hybrid_retrieve("Lua 分布式锁", learner, top_k=3, mode="hybrid_rrf_boost", window_radius=0)

    assert res["trace"]["degradedMode"] == "keyword_only"
    assert res["shouldRefuse"] is False
    assert len(res["chunks"]) == 1
    assert res["chunks"][0]["lesson_id"] == 104


def test_conditional_rerank_plan_checks_disagreement_and_close_margin():
    agree_clear = [
        {"lesson_id": 101, "owner_user_id": None, "vec_rank": 1, "kw_rank": 1, "rrf": 0.032},
        {"lesson_id": 102, "owner_user_id": None, "vec_rank": 2, "kw_rank": 2, "rrf": 0.025},
    ]
    limit, reason = _rerank_plan(agree_clear, 15, policy="conditional")
    assert limit == 0 and reason == "agreement_clear_margin"

    agree_close = [
        {"lesson_id": 101, "owner_user_id": None, "vec_rank": 1, "kw_rank": 1, "rrf": 0.0300},
        {"lesson_id": 102, "owner_user_id": None, "vec_rank": 2, "kw_rank": 2, "rrf": 0.0290},
        {"lesson_id": 103, "owner_user_id": None, "vec_rank": 3, "kw_rank": 3, "rrf": 0.0200},
        {"lesson_id": 104, "owner_user_id": None, "vec_rank": 4, "kw_rank": 4, "rrf": 0.0190},
        {"lesson_id": 201, "owner_user_id": None, "vec_rank": 5, "kw_rank": 5, "rrf": 0.0180},
        {"lesson_id": 202, "owner_user_id": None, "vec_rank": 6, "kw_rank": 6, "rrf": 0.0170},
    ]
    limit2, reason2 = _rerank_plan(agree_close, 15, policy="conditional")
    assert limit2 == 5 and reason2 == "close_margin"

    disagree = [
        {"lesson_id": 101, "owner_user_id": None, "vec_rank": 1, "kw_rank": 3, "rrf": 0.031},
        {"lesson_id": 104, "owner_user_id": None, "vec_rank": 2, "kw_rank": 1, "rrf": 0.030},
    ]
    limit3, reason3 = _rerank_plan(disagree, 15, policy="conditional")
    assert limit3 == 2 and reason3 == "disagreement"


def test_evaluator_60_cases_refused_answerable_not_counted_as_hit_and_stratified_judge():
    assert len(EVAL_CASES) == 60
    assert sum(1 for c in EVAL_CASES if c["split"] == "dev") == 35
    assert sum(1 for c in EVAL_CASES if c["split"] == "holdout") == 25

    answerable = [c for c in EVAL_CASES if "expectedLesson" in c]
    sample = _stratified_sample(answerable, 6)
    assert len({c["category"] for c in sample}) == 6

    # Verify refused answerable query is NOT credited as a hit!
    def fake_retrieve(query, learner, **kwargs):
        return {
            "chunks": [{"lesson_id": 101, "content": "纯内存 多路复用", "boost": 1.0}],
            "retrievalMs": 10,
            "maxVecSim": 0.30,
            "maxKwScore": 0.01,
            "maxRerankScore": None,
            "shouldRefuse": True,
            "trace": {"rerankReason": "baseline"},
        }

    with patch("app.rag.evaluator.hybrid_retrieve", side_effect=fake_retrieve):
        rep = _eval_strategy("hybrid_rrf", split="dev")

    assert rep["hitRateAt1"] == 0.0
    assert rep["falseRefusalRate"] == 100.0
    assert rep["oodRefusalRate"] == 100.0
    assert rep["refusalAccuracy"] < 50.0

