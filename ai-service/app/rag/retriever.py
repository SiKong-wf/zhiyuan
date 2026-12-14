import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

from app.core.config import settings
from app.core.db import get_pg_conn, get_redis_client
from app.rag.chunker import tokenize_for_tsv
from app.rag.embedder import embedder

logger = logging.getLogger(__name__)
EMPTY_SENTINEL = "__NONE__"


@dataclass
class LearnerContext:
    user_id: int
    purchased_course_ids: List[int] = field(default_factory=list)
    purchased_course_titles: List[str] = field(default_factory=list)
    current_course_id: Optional[int] = None
    current_course_title: str = ""
    current_lesson_id: Optional[int] = None
    current_lesson_title: str = ""
    read_percent: int = 0
    active_heading: str = ""
    completed_lesson_titles: List[str] = field(default_factory=list)
    snapshot_source: str = "none"


def load_learner_context(
    user_id: int,
    override_course_id: Optional[int] = None,
    override_lesson_id: Optional[int] = None,
) -> LearnerContext:
    ctx = LearnerContext(user_id=user_id)
    r = get_redis_client()

    purchased_ids: Optional[Set[int]] = None
    try:
        cached = r.smembers(f"auth:purchased:{user_id}")
        if cached:
            if EMPTY_SENTINEL in cached:
                purchased_ids = set()
            else:
                purchased_ids = {int(x) for x in cached}
    except Exception as exc:
        logger.warning("Redis read purchased failed: %s", exc)

    try:
        snap = r.hgetall(f"progress:user:{user_id}")
        if snap and snap.get("lesson_id"):
            ctx.current_course_id = int(snap["course_id"])
            ctx.current_lesson_id = int(snap["lesson_id"])
            ctx.read_percent = int(snap.get("read_percent", 0))
            ctx.active_heading = snap.get("active_heading", "")
            ctx.snapshot_source = "redis"
    except Exception as exc:
        logger.warning("Redis read progress snapshot failed: %s", exc)

    if override_course_id is not None:
        ctx.current_course_id = override_course_id
    if override_lesson_id is not None:
        ctx.current_lesson_id = override_lesson_id

    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            if purchased_ids is None:
                cur.execute(
                    "SELECT course_id FROM user_course_purchases WHERE user_id = %s AND status = 'ACTIVE'",
                    (user_id,),
                )
                purchased_ids = {int(row["course_id"]) for row in cur.fetchall()}

            ctx.purchased_course_ids = sorted(purchased_ids)

            if ctx.purchased_course_ids:
                cur.execute(
                    "SELECT title FROM courses WHERE id = ANY(%s) ORDER BY id",
                    (ctx.purchased_course_ids,),
                )
                ctx.purchased_course_titles = [row["title"] for row in cur.fetchall()]

            if ctx.current_lesson_id is None:
                cur.execute(
                    """
                    SELECT course_id, lesson_id, read_percent, active_heading
                    FROM user_lesson_progress
                    WHERE user_id = %s
                    ORDER BY last_read_at DESC
                    LIMIT 1
                    """,
                    (user_id,),
                )
                row = cur.fetchone()
                if row:
                    ctx.current_course_id = int(row["course_id"])
                    ctx.current_lesson_id = int(row["lesson_id"])
                    ctx.read_percent = int(row["read_percent"])
                    ctx.active_heading = row["active_heading"] or ""
                    ctx.snapshot_source = "postgres"

            if ctx.current_lesson_id is not None:
                cur.execute(
                    """
                    SELECT l.title AS lesson_title, c.id AS course_id, c.title AS course_title
                    FROM lessons l
                    JOIN courses c ON c.id = l.course_id
                    WHERE l.id = %s
                    """,
                    (ctx.current_lesson_id,),
                )
                row = cur.fetchone()
                if row:
                    ctx.current_lesson_title = row["lesson_title"]
                    ctx.current_course_id = int(row["course_id"])
                    ctx.current_course_title = row["course_title"]

            cur.execute(
                """
                SELECT l.title
                FROM user_lesson_progress p
                JOIN lessons l ON l.id = p.lesson_id
                WHERE p.user_id = %s AND p.is_completed = TRUE
                ORDER BY l.course_id, l.chapter_id, l.lesson_order
                LIMIT 20
                """,
                (user_id,),
            )
            ctx.completed_lesson_titles = [row["title"] for row in cur.fetchall()]

    return ctx


def hybrid_retrieve(
    query: str,
    learner: LearnerContext,
    selected_text: Optional[str] = None,
    top_k: int = 5,
    mode: str = "hybrid_rrf_boost",  # vector_only | hybrid_rrf | hybrid_rrf_boost
) -> Dict[str, Any]:
    """
    Dual-Layer SQL-level permission hard-filtered Parent-Child retrieval:
    Layer 1 (Public/Course): owner_user_id IS NULL AND (course_id IN purchased OR is_free = TRUE)
    Layer 2 (Private Notes): owner_user_id = current_user_id
    """
    t0 = time.perf_counter()
    search_text = f"{query} {selected_text or ''}".strip()
    query_vec = embedder.embed_query(search_text)
    tokenized_query = tokenize_for_tsv(search_text)
    tokens = [t for t in tokenized_query.split() if len(t) >= 2][:12]
    or_tsquery = " | ".join(tokens) if tokens else ""

    allowed_ids = learner.purchased_course_ids if learner.purchased_course_ids else [-1]

    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            # Enable pgvector 0.8+ iterative scan safely to prevent HNSW post-filtering holes
            try:
                cur.execute("SAVEPOINT sp_hnsw_iter")
                cur.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
                cur.execute("RELEASE SAVEPOINT sp_hnsw_iter")
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT sp_hnsw_iter")

            # Path 1A: Pure Public Course Vector HNSW recall (zero private-note graph pollution)
            cur.execute(
                """
                SELECT k.id, k.course_id, k.chapter_id, k.lesson_id, k.is_free,
                       k.section_title, k.content, k.parent_id,
                       NULL::BIGINT AS owner_user_id, 'COURSE' AS source_type,
                       c.title AS course_title, l.title AS lesson_title,
                       1 - (k.embedding <=> %s::vector) AS vec_sim
                FROM course_knowledge_chunk k
                JOIN courses c ON c.id = k.course_id
                JOIN lessons l ON l.id = k.lesson_id
                WHERE k.course_id = ANY(%s) OR k.is_free = TRUE
                ORDER BY k.embedding <=> %s::vector
                LIMIT 20
                """,
                (query_vec, allowed_ids, query_vec),
            )
            pub_vec_rows = cur.fetchall()

            # Path 1B: Hash-Partitioned Private Knowledge Vector HNSW recall (hits only 1 shard)
            cur.execute(
                """
                SELECT p.id, p.course_id, p.chapter_id, p.lesson_id, FALSE AS is_free,
                       p.section_title, p.content, NULL::BIGINT AS parent_id,
                       p.owner_user_id, p.source_type,
                       c.title AS course_title, l.title AS lesson_title,
                       1 - (p.embedding <=> %s::vector) AS vec_sim
                FROM user_private_chunk p
                JOIN courses c ON c.id = p.course_id
                JOIN lessons l ON l.id = p.lesson_id
                WHERE p.owner_user_id = %s
                ORDER BY p.embedding <=> %s::vector
                LIMIT 8
                """,
                (query_vec, learner.user_id, query_vec),
            )
            priv_vec_rows = cur.fetchall()

            vec_rows = sorted(
                [("pub", r) for r in pub_vec_rows] + [("priv", r) for r in priv_vec_rows],
                key=lambda x: float(x[1]["vec_sim"]),
                reverse=True,
            )[:20]

            # Path 2: Keyword full-text GIN recall across public + private partition
            kw_rows = []
            if mode != "vector_only" and or_tsquery:
                cur.execute(
                    """
                    SELECT k.id, k.course_id, k.chapter_id, k.lesson_id, k.is_free,
                           k.section_title, k.content, k.parent_id,
                           NULL::BIGINT AS owner_user_id, 'COURSE' AS source_type,
                           c.title AS course_title, l.title AS lesson_title,
                           ts_rank_cd(k.tsv, to_tsquery('simple', %s)) AS kw_score
                    FROM course_knowledge_chunk k
                    JOIN courses c ON c.id = k.course_id
                    JOIN lessons l ON l.id = k.lesson_id
                    WHERE (k.course_id = ANY(%s) OR k.is_free = TRUE)
                      AND k.tsv @@ to_tsquery('simple', %s)
                    ORDER BY kw_score DESC
                    LIMIT 20
                    """,
                    (or_tsquery, allowed_ids, or_tsquery),
                )
                pub_kw_rows = cur.fetchall()

                cur.execute(
                    """
                    SELECT p.id, p.course_id, p.chapter_id, p.lesson_id, FALSE AS is_free,
                           p.section_title, p.content, NULL::BIGINT AS parent_id,
                           p.owner_user_id, p.source_type,
                           c.title AS course_title, l.title AS lesson_title,
                           ts_rank_cd(p.tsv, to_tsquery('simple', %s)) AS kw_score
                    FROM user_private_chunk p
                    JOIN courses c ON c.id = p.course_id
                    JOIN lessons l ON l.id = p.lesson_id
                    WHERE p.owner_user_id = %s
                      AND p.tsv @@ to_tsquery('simple', %s)
                    ORDER BY kw_score DESC
                    LIMIT 8
                    """,
                    (or_tsquery, learner.user_id, or_tsquery),
                )
                priv_kw_rows = cur.fetchall()

                kw_rows = sorted(
                    [("pub", r) for r in pub_kw_rows] + [("priv", r) for r in priv_kw_rows],
                    key=lambda x: float(x[1]["kw_score"]),
                    reverse=True,
                )[:20]

            # Fuse candidates (keyed by (scope, id) to avoid PK collision between public & private tables)
            rrf_k = settings.rrf_k
            candidates: Dict[tuple, Dict[str, Any]] = {}

            for rank, (scope, row) in enumerate(vec_rows, start=1):
                ckey = (scope, int(row["id"]))
                candidates[ckey] = {
                    **row,
                    "vec_sim": float(row["vec_sim"]),
                    "vec_rank": rank,
                    "kw_score": 0.0,
                    "kw_rank": None,
                    "rrf": (float(row["vec_sim"]) if mode == "vector_only" else 1.0 / (rrf_k + rank)),
                }

            for rank, (scope, row) in enumerate(kw_rows, start=1):
                ckey = (scope, int(row["id"]))
                if ckey in candidates:
                    candidates[ckey]["kw_score"] = float(row["kw_score"])
                    candidates[ckey]["kw_rank"] = rank
                    candidates[ckey]["rrf"] += 1.0 / (rrf_k + rank)
                else:
                    candidates[ckey] = {
                        **row,
                        "vec_sim": 0.0,
                        "vec_rank": None,
                        "kw_score": float(row["kw_score"]),
                        "kw_rank": rank,
                        "rrf": 1.0 / (rrf_k + rank),
                    }

            for item in candidates.values():
                boost = 1.0
                if mode == "hybrid_rrf_boost":
                    if item.get("owner_user_id") == learner.user_id:
                        boost = settings.private_note_boost
                    elif learner.current_lesson_id and int(item["lesson_id"]) == learner.current_lesson_id:
                        boost = settings.current_lesson_boost
                    elif learner.current_course_id and int(item["course_id"]) == learner.current_course_id:
                        boost = settings.current_course_boost
                item["boost"] = boost
                item["final_score"] = item["rrf"] * boost

            ranked = sorted(candidates.values(), key=lambda x: x["final_score"], reverse=True)[:top_k]

            # Parent Expansion: load full section text for matched child chunks
            parent_ids = list({int(c["parent_id"]) for c in ranked if c.get("parent_id") is not None})
            parent_map: Dict[int, str] = {}
            if parent_ids:
                cur.execute(
                    "SELECT id, content FROM course_knowledge_parent WHERE id = ANY(%s)",
                    (parent_ids,),
                )
                for p in cur.fetchall():
                    parent_map[int(p["id"])] = p["content"]

            for item in ranked:
                pid = item.get("parent_id")
                if pid is not None and int(pid) in parent_map:
                    item["llm_content"] = parent_map[int(pid)]
                    item["parent_expanded"] = True
                else:
                    item["llm_content"] = item["content"]
                    item["parent_expanded"] = False

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    max_vec_sim = max((c["vec_sim"] for c in ranked), default=0.0)
    max_kw_score = max((c["kw_score"] for c in ranked), default=0.0)

    # Strict refusal gate: require semantic relevance >= threshold, or strong technical keyword match with moderate semantic floor
    should_refuse = len(ranked) == 0 or (
        max_vec_sim < settings.min_vector_similarity
        and not (max_vec_sim >= 0.40 and max_kw_score >= 0.15)
    )

    trace = {
        "mode": mode,
        "sqlPermissionFilter": f"public(course_id IN {learner.purchased_course_ids} OR is_free=true) UNION private_shard(owner={learner.user_id})",
        "tokenizedKeywords": tokens[:8],
        "vectorHitCount": len(vec_rows),
        "keywordHitCount": len(kw_rows),
        "maxVecSim": round(max_vec_sim, 4),
        "maxKwScore": round(max_kw_score, 4),
        "refusalThreshold": {
            "minVecSim": settings.min_vector_similarity,
            "minKwScore": settings.min_keyword_score,
            "triggered": should_refuse,
        },
        "retrievalMs": elapsed_ms,
        "candidates": [
            {
                "lessonId": int(c["lesson_id"]),
                "lessonTitle": c["lesson_title"],
                "sectionTitle": c["section_title"],
                "sourceType": c["source_type"],
                "isFree": bool(c["is_free"]),
                "vecSim": round(c["vec_sim"], 4),
                "vecRank": c["vec_rank"],
                "kwScore": round(c["kw_score"], 4),
                "kwRank": c["kw_rank"],
                "rrfScore": round(c["rrf"], 5),
                "boost": c["boost"],
                "finalScore": round(c["final_score"], 5),
                "parentExpanded": c["parent_expanded"],
            }
            for c in ranked
        ],
    }

    return {
        "chunks": ranked,
        "retrievalMs": elapsed_ms,
        "maxVecSim": round(max_vec_sim, 4),
        "maxKwScore": round(max_kw_score, 4),
        "shouldRefuse": should_refuse,
        "trace": trace,
    }
