import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

from app.core.config import settings
from app.core.db import get_pg_conn, get_redis_client
from app.rag.chunker import tokenize_for_tsv
from app.rag.embedder import EmbeddingUnavailableError, embedder
from app.rag.reranker import reranker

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

    ctx.current_course_id = override_course_id
    ctx.current_lesson_id = override_lesson_id
    try:
        key = f"progress:user:{user_id}"
        if override_lesson_id is not None:
            key += f":lesson:{override_lesson_id}"
        snap = r.hgetall(key)
        if (snap and snap.get("lesson_id")
                and (override_lesson_id is None or int(snap["lesson_id"]) == override_lesson_id)
                and (override_course_id is None or int(snap["course_id"]) == override_course_id)):
            ctx.current_course_id = int(snap["course_id"])
            ctx.current_lesson_id = int(snap["lesson_id"])
            ctx.read_percent = int(snap.get("read_percent", 0))
            ctx.active_heading = snap.get("active_heading", "")
            ctx.snapshot_source = "redis"
    except Exception as exc:
        logger.warning("Redis read progress snapshot failed: %s", exc)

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

            if ctx.snapshot_source == "none":
                cur.execute(
                    """
                    SELECT course_id, lesson_id, read_percent, active_heading
                    FROM user_lesson_progress
                    WHERE user_id = %s
                      AND lesson_id = COALESCE(%s::bigint, lesson_id)
                      AND course_id = COALESCE(%s::bigint, course_id)
                    ORDER BY last_read_at DESC
                    LIMIT 1
                    """,
                    (user_id, override_lesson_id, override_course_id),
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

            if ctx.current_course_id is not None:
                cur.execute(
                    """
                    SELECT l.title
                    FROM user_lesson_progress p
                    JOIN lessons l ON l.id = p.lesson_id
                    WHERE p.user_id = %s AND l.course_id = %s AND p.is_completed = TRUE
                    ORDER BY l.chapter_id, l.lesson_order
                    LIMIT 200
                    """,
                    (user_id, ctx.current_course_id),
                )
            else:
                cur.execute(
                    """
                    SELECT l.title
                    FROM user_lesson_progress p
                    JOIN lessons l ON l.id = p.lesson_id
                    WHERE p.user_id = %s AND p.is_completed = TRUE
                    ORDER BY p.last_read_at DESC
                    LIMIT 20
                    """,
                    (user_id,),
                )
            ctx.completed_lesson_titles = [row["title"] for row in cur.fetchall()]

    return ctx


def _strip_chunk_header(content: str) -> tuple[str, str]:
    """Split enriched chunk content into (breadcrumb_header, body)."""
    if content.startswith("【") and "\n" in content:
        header, body = content.split("\n", 1)
        return header.strip(), body.strip()
    return "", content.strip()


def _dedup_overlap(prev_text: str, next_text: str, max_overlap: int = 60) -> str:
    """Remove trailing-prefix overlap introduced during chunking when stitching adjacent chunks."""
    if not prev_text or not next_text:
        return next_text
    limit = min(max_overlap, len(prev_text), len(next_text))
    for k in range(limit, 7, -1):
        if prev_text.endswith(next_text[:k]):
            return next_text[k:].lstrip("\n")
    return next_text


def _assemble_window_text(neighbors: List[Dict[str, Any]]) -> str:
    """Stitch sequential neighbor chunks into one clean, continuous Markdown passage."""
    if not neighbors:
        return ""
    first_header, first_body = _strip_chunk_header(neighbors[0]["content"])
    parts: List[str] = [first_body]
    prev_sec = neighbors[0].get("section_title", "")
    prev_body = first_body

    for nb in neighbors[1:]:
        _, body = _strip_chunk_header(nb["content"])
        sec = nb.get("section_title", "")
        cleaned = _dedup_overlap(prev_body, body)
        if not cleaned:
            continue
        if sec and sec != prev_sec:
            parts.append(f"### {sec}\n{cleaned}")
        else:
            parts.append(cleaned)
        prev_sec = sec
        prev_body = body

    stitched = "\n\n".join(parts)
    return f"{first_header}\n{stitched}" if first_header else stitched


def _compute_context_boost(item: Dict[str, Any], learner: LearnerContext) -> float:
    if item.get("owner_user_id") == learner.user_id:
        return settings.private_note_boost
    if learner.current_lesson_id and int(item["lesson_id"]) == learner.current_lesson_id:
        return settings.current_lesson_boost
    if learner.current_course_id and int(item["course_id"]) == learner.current_course_id:
        return settings.current_course_boost
    return 1.0


def _boost_reason(item: Dict[str, Any], learner: LearnerContext, boost: float) -> Optional[str]:
    if boost <= 1.0:
        return None
    if item.get("owner_user_id") == learner.user_id:
        return "note"
    if learner.current_lesson_id and int(item["lesson_id"]) == learner.current_lesson_id:
        return "lesson"
    if learner.current_course_id and int(item["course_id"]) == learner.current_course_id:
        return "course"
    return None


def _rerank_plan(
    candidates,
    budget: int,
    policy: Optional[str] = None,
) -> tuple[int, str]:
    cand_list = list(candidates)
    effective_policy = (policy or settings.rerank_policy or ("conditional" if settings.adaptive_rerank else "full")).lower()
    if effective_policy == "off" or not settings.use_reranker or budget <= 0 or len(cand_list) < 2:
        return 0, "disabled_or_insufficient"
    if effective_policy == "full":
        return min(budget, len(cand_list)), "full"
    if effective_policy == "top_n":
        return min(budget, max(1, settings.adaptive_rerank_limit), len(cand_list)), "top_n"

    # Conditional policy: rerank only when vector/keyword disagree OR top-1/top-2 RRF margin is close
    vector = next((c for c in cand_list if c["vec_rank"] == 1), None)
    keyword = next((c for c in cand_list if c["kw_rank"] == 1), None)
    ordered = sorted(cand_list, key=lambda x: x["rrf"], reverse=True)
    close_margin = (
        len(ordered) >= 2
        and (ordered[0]["rrf"] - ordered[1]["rrf"]) < settings.rerank_margin_threshold
    )
    if vector and keyword:
        if vector["lesson_id"] != keyword["lesson_id"] or vector.get("owner_user_id") != keyword.get("owner_user_id"):
            return min(budget, max(1, settings.adaptive_rerank_limit), len(cand_list)), "disagreement"
        if close_margin:
            return min(budget, max(1, settings.adaptive_rerank_limit), len(cand_list)), "close_margin"
        return 0, "agreement_clear_margin"
    if close_margin:
        return min(budget, max(1, settings.adaptive_rerank_limit), len(cand_list)), "close_margin_single_channel"
    return 0, "single_channel_clear"


def hybrid_retrieve(
    query: str,
    learner: LearnerContext,
    selected_text: Optional[str] = None,
    top_k: int = 5,
    mode: str = "hybrid_rrf_boost",  # vector_only | hybrid_rrf | hybrid_rrf_boost
    window_radius: Optional[int] = None,
    rerank_top_n: Optional[int] = None,
    rerank_policy: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Dual-Layer SQL-level permission hard-filtered Sentence Window retrieval:
    Layer 1 (Public/Course): course_id IN purchased OR is_free = TRUE
    Layer 2 (Private Notes): owner_user_id = current_user_id

    DB connection is acquired from pool for recall, released BEFORE reranking,
    and re-acquired only for version-scoped neighbor window expansion.
    """
    t0 = time.perf_counter()
    search_text = f"{query} {selected_text or ''}".strip()
    tokenized_query = tokenize_for_tsv(search_text)
    tokens = [t for t in tokenized_query.split() if len(t) >= 2][:12]
    or_tsquery = " | ".join(tokens) if tokens else ""

    t_embed = time.perf_counter()
    degraded_mode: Optional[str] = None
    query_vec: Optional[List[float]] = None
    try:
        query_vec = embedder.embed_query(search_text)
    except EmbeddingUnavailableError as exc:
        logger.warning("Embedder unavailable; degrading retrieval to keyword-only FTS: %s", exc)
        degraded_mode = "keyword_only"
    embed_ms = int((time.perf_counter() - t_embed) * 1000)

    allowed_ids = learner.purchased_course_ids if learner.purchased_course_ids else [-1]

    t_db = time.perf_counter()
    vec_rows: List[tuple[str, Dict[str, Any]]] = []
    kw_rows: List[tuple[str, Dict[str, Any]]] = []
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            if query_vec is not None:
                # Enable pgvector 0.8+ iterative scan safely to prevent HNSW post-filtering holes
                try:
                    cur.execute("SAVEPOINT sp_hnsw_iter")
                    cur.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
                    cur.execute("RELEASE SAVEPOINT sp_hnsw_iter")
                except Exception:
                    cur.execute("ROLLBACK TO SAVEPOINT sp_hnsw_iter")

                # Path 1A: Pure Public Course Vector HNSW recall (version-aligned)
                cur.execute(
                    """
                    SELECT k.id, k.course_id, k.chapter_id, k.lesson_id, k.is_free,
                           k.section_title, k.content, k.chunk_index, k.index_version,
                           NULL::BIGINT AS owner_user_id, 'COURSE' AS source_type,
                           c.title AS course_title, l.title AS lesson_title,
                           1 - (k.embedding <=> %s::vector) AS vec_sim
                    FROM course_knowledge_chunk k
                    JOIN courses c ON c.id = k.course_id
                    JOIN lessons l ON l.id = k.lesson_id
                    WHERE (k.course_id = ANY(%s) OR k.is_free = TRUE)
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
                           p.section_title, p.content, NULL::INT AS chunk_index, p.index_version,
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
            if (mode != "vector_only" or degraded_mode == "keyword_only") and or_tsquery:
                cur.execute(
                    """
                    SELECT k.id, k.course_id, k.chapter_id, k.lesson_id, k.is_free,
                           k.section_title, k.content, k.chunk_index, k.index_version,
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
                           p.section_title, p.content, NULL::INT AS chunk_index, p.index_version,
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
    db_recall_ms = int((time.perf_counter() - t_db) * 1000)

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

    reason = "baseline"
    rerank_used = False
    rerank_ms = 0
    coarse: List[Dict[str, Any]] = []

    if mode == "hybrid_rrf_boost":
        # Stage 1: RRF coarse ranking -> Top-N candidates (DB connection already released!)
        effective_rerank_n = settings.rerank_top_n if rerank_top_n is None else rerank_top_n
        limit, reason = _rerank_plan(candidates.values(), effective_rerank_n, policy=rerank_policy)
        coarse = sorted(candidates.values(), key=lambda x: x["rrf"], reverse=True)[:limit]
        rerank_scores = None
        if coarse:
            rerank_scores, rerank_ms = reranker.rerank(search_text, [c["content"] for c in coarse])
            if rerank_scores is None or len(rerank_scores) != len(coarse):
                rerank_scores = None
                reason = "model_fallback"

        if rerank_scores is not None:
            rerank_used = True
            # Stage 3: Gated gentle context boost (only boost when relevance passes threshold)
            for item, rscore in zip(coarse, rerank_scores):
                item["rerank_score"] = rscore
                boost = (
                    _compute_context_boost(item, learner)
                    if rscore >= settings.rerank_boost_threshold
                    else 1.0
                )
                item["boost"] = boost
                item["boost_reason"] = _boost_reason(item, learner, boost)
                item["final_score"] = rscore * boost
            ranked = sorted(coarse, key=lambda x: x["final_score"], reverse=True)[:top_k]
        else:
            # Graceful fallback: RRF + gentle context boost without cross-encoder
            for item in candidates.values():
                item["rerank_score"] = None
                boost = _compute_context_boost(item, learner)
                item["boost"] = boost
                item["boost_reason"] = _boost_reason(item, learner, boost)
                item["final_score"] = item["rrf"] * boost
            ranked = sorted(candidates.values(), key=lambda x: x["final_score"], reverse=True)[:top_k]
    else:
        for item in candidates.values():
            item["rerank_score"] = None
            item["boost"] = 1.0
            item["boost_reason"] = None
            item["final_score"] = item["rrf"]
        ranked = sorted(candidates.values(), key=lambda x: x["final_score"], reverse=True)[:top_k]

    # Sentence Window Expansion: batch-fetch [idx - W, idx + W] neighbors scoped by (lesson_id, index_version)
    t_win = time.perf_counter()
    radius = max(0, settings.window_radius if window_radius is None else window_radius)
    lesson_bounds: Dict[tuple[int, Optional[str]], tuple[int, int]] = {}
    for item in ranked:
        cidx = item.get("chunk_index")
        if cidx is None:
            continue
        lid = int(item["lesson_id"])
        iver = item.get("index_version")
        bkey = (lid, iver)
        lo = max(0, int(cidx) - radius)
        hi = int(cidx) + radius
        if bkey in lesson_bounds:
            prev_lo, prev_hi = lesson_bounds[bkey]
            lesson_bounds[bkey] = (min(prev_lo, lo), max(prev_hi, hi))
        else:
            lesson_bounds[bkey] = (lo, hi)

    neighbor_map: Dict[tuple[int, Optional[str], int], Dict[str, Any]] = {}
    if lesson_bounds and radius > 0:
        with get_pg_conn() as conn, conn.cursor() as cur:
            conds = []
            params: List[Any] = []
            for (lid, iver), (lo, hi) in lesson_bounds.items():
                if iver:
                    conds.append("(lesson_id = %s AND index_version = %s AND chunk_index BETWEEN %s AND %s)")
                    params.extend([lid, iver, lo, hi])
                else:
                    conds.append("(lesson_id = %s AND chunk_index BETWEEN %s AND %s)")
                    params.extend([lid, lo, hi])
            cur.execute(
                f"""
                SELECT lesson_id, index_version, chunk_index, section_title, content
                FROM course_knowledge_chunk
                WHERE {' OR '.join(conds)}
                ORDER BY lesson_id, chunk_index
                """,
                params,
            )
            for nb in cur.fetchall():
                n_lid = int(nb["lesson_id"])
                n_ver = nb.get("index_version")
                n_idx = int(nb["chunk_index"])
                neighbor_map[(n_lid, n_ver, n_idx)] = nb
                neighbor_map.setdefault((n_lid, None, n_idx), nb)

    for item in ranked:
        cidx = item.get("chunk_index")
        if cidx is not None and radius > 0:
            lid = int(item["lesson_id"])
            iver = item.get("index_version")
            lo = max(0, int(cidx) - radius)
            hi = int(cidx) + radius
            neighbors = [
                neighbor_map[(lid, iver, i)]
                for i in range(lo, hi + 1)
                if (lid, iver, i) in neighbor_map
            ]
            if len(neighbors) > 1:
                actual_lo = int(neighbors[0]["chunk_index"])
                actual_hi = int(neighbors[-1]["chunk_index"])
                item["llm_content"] = _assemble_window_text(neighbors)
                item["window_expanded"] = True
                item["window_range"] = (actual_lo, actual_hi)
            else:
                item["llm_content"] = item["content"]
                item["window_expanded"] = False
                item["window_range"] = (int(cidx), int(cidx))
        else:
            item["llm_content"] = item["content"]
            item["window_expanded"] = False
            item["window_range"] = None
    window_expand_ms = int((time.perf_counter() - t_win) * 1000)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    max_vec_sim = max((c["vec_sim"] for c in ranked), default=0.0)
    max_kw_score = max((c["kw_score"] for c in ranked), default=0.0)
    max_rerank_score = max(
        (c["rerank_score"] for c in ranked if c.get("rerank_score") is not None),
        default=0.0,
    )

    # Strict refusal gate: prefer cross-encoder score when active, else handle keyword-only / vector+keyword floor
    if rerank_used:
        should_refuse = len(ranked) == 0 or max_rerank_score < settings.min_rerank_score
    elif degraded_mode == "keyword_only":
        should_refuse = len(ranked) == 0 or max_kw_score < settings.min_keyword_score
    else:
        should_refuse = len(ranked) == 0 or (
            max_vec_sim < settings.min_vector_similarity
            and not (max_vec_sim >= 0.40 and max_kw_score >= 0.15)
        )

    trace = {
        "mode": mode,
        "degradedMode": degraded_mode,
        "embedderBackend": embedder.backend_name if degraded_mode is None else "unavailable",
        "indexVersion": embedder.index_version,
        "sqlPermissionFilter": f"public(course_id IN {learner.purchased_course_ids} OR is_free=true) UNION private_shard(owner={learner.user_id})",
        "tokenizedKeywords": tokens[:8],
        "vectorHitCount": len(vec_rows),
        "keywordHitCount": len(kw_rows),
        "maxVecSim": round(max_vec_sim, 4),
        "maxKwScore": round(max_kw_score, 4),
        "maxRerankScore": round(max_rerank_score, 4) if rerank_used else None,
        "rerankerBackend": reranker.backend_name if rerank_used else "skipped",
        "rerankReason": reason,
        "rerankCount": len(coarse) if rerank_used else 0,
        "rerankMs": rerank_ms,
        "stageMs": {
            "embedMs": embed_ms,
            "dbRecallMs": db_recall_ms,
            "rerankMs": rerank_ms,
            "windowExpandMs": window_expand_ms,
            "totalRetrievalMs": elapsed_ms,
        },
        "refusalThreshold": {
            "minVecSim": settings.min_vector_similarity,
            "minKwScore": settings.min_keyword_score,
            "minRerankScore": settings.min_rerank_score if rerank_used else None,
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
                "indexVersion": c.get("index_version"),
                "vecSim": round(c["vec_sim"], 4),
                "vecRank": c["vec_rank"],
                "kwScore": round(c["kw_score"], 4),
                "kwRank": c["kw_rank"],
                "rrfScore": round(c["rrf"], 5),
                "rerankScore": round(c["rerank_score"], 4) if c.get("rerank_score") is not None else None,
                "boost": c["boost"],
                "boostReason": c.get("boost_reason"),
                "finalScore": round(c["final_score"], 5),
                "windowExpanded": c["window_expanded"],
                "windowRange": f"{c['window_range'][0]}-{c['window_range'][1]}" if c.get("window_range") else None,
            }
            for c in ranked
        ],
    }

    return {
        "chunks": ranked,
        "retrievalMs": elapsed_ms,
        "maxVecSim": round(max_vec_sim, 4),
        "maxKwScore": round(max_kw_score, 4),
        "maxRerankScore": round(max_rerank_score, 4) if rerank_used else None,
        "shouldRefuse": should_refuse,
        "trace": trace,
    }
