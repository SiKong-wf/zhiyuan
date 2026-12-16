import json
import logging
import time
from typing import Any, Dict, List, Optional
from contextlib import contextmanager
from contextvars import ContextVar
from app.core.tracing import get_current_trace_id

from app.core.config import settings
from app.core.db import get_pg_conn
from app.rag.book_parser import parse_book_to_lessons
from app.rag.chunker import (
    chunk_markdown,
    compute_content_hash,
    tokenize_for_tsv,
)
from app.rag.embedder import EmbeddingUnavailableError, embedder

logger = logging.getLogger(__name__)


# A delivery owns one transaction across all writes, including the inbox receipt.
_delivery_conn = ContextVar("delivery_conn", default=None)


@contextmanager
def _job_conn():
    current = _delivery_conn.get()
    if current is not None:
        yield current
    else:
        with get_pg_conn() as conn:
            yield conn
            conn.commit()


@contextmanager
def delivery(msg_id: str, event: str):
    with get_pg_conn() as conn:
        claimed = conn.execute(
            """INSERT INTO mq_consumed_log (msg_id, event_type) VALUES (%s, %s)
               ON CONFLICT (msg_id) DO NOTHING RETURNING msg_id""", (msg_id, event)
        ).fetchone()
        token = _delivery_conn.set(conn)
        try:
            yield bool(claimed)
            conn.commit()
        finally:
            _delivery_conn.reset(token)


def record_delivery_failure(payload, exc):
    job = payload.get("jobId")
    if job:
        _update_job(int(job), "FAILED", error_message=str(exc))
        _refresh_parent_book_job(payload.get("parentJobId"))


def _update_job(
    job_id: Optional[int],
    status: str,
    child_count: int = 0,
    elapsed_ms: int = 0,
    error_message: str = "",
) -> None:
    if not job_id:
        return
    try:
        with _job_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE rag_ingest_jobs
                    SET status = %s, child_count = %s,
                        elapsed_ms = %s, error_message = %s, updated_at = NOW()
                    WHERE id = %s
                    """,
                    (status, child_count, elapsed_ms, error_message[:500], job_id),
                )
    except Exception as exc:
        if _delivery_conn.get() is not None:
            raise
        logger.warning("Failed updating rag_ingest_jobs id=%s: %s", job_id, exc)


def _refresh_parent_book_job(parent_job_id: Optional[int]) -> None:
    """Recompute BOOK_IMPORT parent job progress & terminal status from its LESSON_SYNC children."""
    if not parent_job_id:
        return
    try:
        with _job_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM rag_ingest_jobs WHERE id=%s FOR UPDATE", (parent_job_id,))
                cur.execute(
                    """
                    SELECT
                        COUNT(*) AS total,
                        COUNT(*) FILTER (WHERE status IN ('SUCCEEDED', 'FAILED')) AS done_cnt,
                        COUNT(*) FILTER (WHERE status = 'FAILED') AS failed_cnt,
                        COALESCE(SUM(child_count), 0) AS total_children,
                        COALESCE(SUM(elapsed_ms), 0) AS total_elapsed
                    FROM rag_ingest_jobs
                    WHERE parent_job_id = %s
                    """,
                    (parent_job_id,),
                )
                row = cur.fetchone()
                if not row or int(row["total"]) == 0:
                    return

                total = int(row["total"])
                done_cnt = int(row["done_cnt"])
                failed_cnt = int(row["failed_cnt"])

                if done_cnt >= total:
                    new_status = "PARTIAL_FAILED" if failed_cnt > 0 else "SUCCEEDED"
                    err_msg = f"{failed_cnt}/{total} 个小节入库失败，可展开重试" if failed_cnt > 0 else ""
                else:
                    new_status = "EMBEDDING"
                    err_msg = ""

                cur.execute(
                    """
                    UPDATE rag_ingest_jobs
                    SET status = %s,
                        total_lessons = %s,
                        processed_lessons = %s,
                        child_count = %s,
                        elapsed_ms = %s,
                        error_message = %s,
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (
                        new_status,
                        total,
                        done_cnt,
                        int(row["total_children"]),
                        int(row["total_elapsed"]),
                        err_msg,
                        parent_job_id,
                    ),
                )
    except Exception as exc:
        if _delivery_conn.get() is not None:
            raise
        logger.warning("Failed refreshing parent book job id=%s: %s", parent_job_id, exc)


def sync_lesson(
    lesson_id: int,
    force: bool = False,
    job_id: Optional[int] = None,
    parent_job_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Idempotently chunk, embed, and atomically replace chunks for one Markdown lesson."""
    t0 = time.perf_counter()
    try:
        _update_job(job_id, "PARSING")

        with _job_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT l.id, l.course_id, l.chapter_id, l.chapter_title, l.title,
                           (l.is_free OR c.is_free) AS effective_is_free,
                           l.markdown_content, c.title AS course_title
                    FROM lessons l
                    JOIN courses c ON c.id = l.course_id
                    WHERE l.id = %s
                    """,
                    (lesson_id,),
                )
                lesson = cur.fetchone()
                if not lesson:
                    cur.execute("DELETE FROM course_knowledge_chunk WHERE lesson_id = %s", (lesson_id,))
                    _update_job(job_id, "SUCCEEDED", 0, int((time.perf_counter() - t0) * 1000))
                    _refresh_parent_book_job(parent_job_id)
                    return {"lessonId": lesson_id, "status": "deleted", "chunks": 0}

                markdown_content = lesson["markdown_content"]
                content_hash = compute_content_hash(
                    lesson["title"],
                    bool(lesson["effective_is_free"]),
                    markdown_content,
                )

                if not force:
                    cur.execute(
                        """
                        SELECT content_hash, embedding_model, chunk_version, index_version
                        FROM course_knowledge_chunk
                        WHERE lesson_id = %s
                        LIMIT 1
                        """,
                        (lesson_id,),
                    )
                    existing = cur.fetchone()
                    if (
                        existing
                        and existing["content_hash"] == content_hash
                        and existing.get("embedding_model") == embedder.model_version
                        and existing.get("chunk_version") == embedder.chunk_version
                        and existing.get("index_version") == embedder.index_version
                    ):
                        elapsed_ms = int((time.perf_counter() - t0) * 1000)
                        _update_job(job_id, "SUCCEEDED", 0, elapsed_ms)
                        _refresh_parent_book_job(parent_job_id)
                        return {
                            "lessonId": lesson_id,
                            "status": "skipped_idempotent",
                            "contentHash": content_hash,
                            "indexVersion": embedder.index_version,
                            "elapsedMs": elapsed_ms,
                        }

                chunks = chunk_markdown(
                    course_title=lesson["course_title"],
                    chapter_title=lesson["chapter_title"],
                    lesson_title=lesson["title"],
                    markdown_content=markdown_content,
                )

                _update_job(job_id, "EMBEDDING", len(chunks))

                all_texts = [c.content for c in chunks]
                try:
                    all_vectors = embedder.embed_texts(all_texts) if all_texts else []
                except EmbeddingUnavailableError as exc:
                    raise EmbeddingUnavailableError(
                        f"向量模型不可用，已暂停写入以防止跨模型索引污染：{exc}"
                    ) from exc

                # Atomic replace within one transaction (only course chunks, preserve private user notes!)
                cur.execute(
                    "DELETE FROM course_knowledge_chunk WHERE lesson_id = %s",
                    (lesson_id,),
                )

                for chunk, vec in zip(chunks, all_vectors):
                    cur.execute(
                        """
                        INSERT INTO course_knowledge_chunk
                            (course_id, chapter_id, lesson_id, is_free, section_title,
                             chunk_index, content, content_hash, embedding, tsv,
                             embedding_model, chunk_version, index_version, updated_at)
                        VALUES
                            (%s, %s, %s, %s, %s, %s, %s, %s, %s, to_tsvector('simple', %s),
                             %s, %s, %s, NOW())
                        """,
                        (
                            lesson["course_id"],
                            lesson["chapter_id"],
                            lesson["id"],
                            bool(lesson["effective_is_free"]),
                            chunk.section_title,
                            chunk.chunk_index,
                            chunk.content,
                            content_hash,
                            vec,
                            chunk.tsv_text,
                            embedder.model_version,
                            embedder.chunk_version,
                            embedder.index_version,
                        ),
                    )

                cur.execute(
                    "UPDATE lessons SET content_hash = %s, index_version = %s WHERE id = %s",
                    (content_hash, embedder.index_version, lesson_id),
                )

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        _update_job(job_id, "SUCCEEDED", len(chunks), elapsed_ms)
        _refresh_parent_book_job(parent_job_id)
        logger.info(
            "Synced lesson_id=%s chunks=%s elapsed=%dms",
            lesson_id,
            len(chunks),
            elapsed_ms,
        )
        return {
            "lessonId": lesson_id,
            "status": "synced",
            "chunks": len(chunks),
            "contentHash": content_hash,
            "embedder": embedder.backend_name,
            "elapsedMs": elapsed_ms,
        }
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if _delivery_conn.get() is not None:
            raise
        _update_job(job_id, "FAILED", 0, elapsed_ms, str(exc))
        _refresh_parent_book_job(parent_job_id)
        raise


def import_book(
    course_id: int,
    job_id: int,
    file_path: str,
    import_mode: str = "APPEND",
    free_first_lesson: bool = True,
) -> Dict[str, Any]:
    """
    Whole-book Markdown import pipeline:
      1. Parse Markdown book into chapters & lessons (Headings -> Regex -> Fixed-length).
      2. Persist lessons atomically in PostgreSQL (REPLACE or APPEND).
      3. Create LESSON_SYNC child jobs & fan out `course.doc.updated` messages to RabbitMQ.
    """
    t0 = time.perf_counter()
    try:
        parsed_lessons = parse_book_to_lessons(file_path)
        if not parsed_lessons:
            raise ValueError("未从上传文档中解析出任何有效章节或小节内容")

        fanout_events: List[Dict[str, Any]] = []
        created_lessons: List[Dict[str, Any]] = []
        mode = (import_mode or "APPEND").upper()

        with _job_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(%s)", (course_id,))
                cur.execute("""SELECT total_lessons FROM rag_ingest_jobs
                               WHERE id=%s AND course_id=%s AND job_type='BOOK_IMPORT' FOR UPDATE""",
                            (job_id, course_id))
                job = cur.fetchone()
                if not job:
                    raise ValueError("Unknown book job")
                if (job["total_lessons"] or 0) > 0:
                    return {"jobId": job_id, "status": "already_imported"}
                if mode == "REPLACE":
                    # Preserve user private notes; clean old course chunks and lessons
                    cur.execute(
                        "DELETE FROM course_knowledge_chunk WHERE course_id = %s",
                        (course_id,),
                    )
                    cur.execute("DELETE FROM lessons WHERE course_id = %s", (course_id,))
                    chapter_offset = 0
                else:
                    cur.execute(
                        "SELECT COALESCE(MAX(chapter_id), 0) AS max_ch FROM lessons WHERE course_id = %s",
                        (course_id,),
                    )
                    chapter_offset = int(cur.fetchone()["max_ch"])

                for idx, item in enumerate(parsed_lessons):
                    is_free = bool(free_first_lesson and idx == 0)
                    ch_id = item.chapter_id + chapter_offset
                    c_hash = compute_content_hash(item.title, is_free, item.markdown_content)

                    cur.execute(
                        """
                        INSERT INTO lessons
                            (course_id, chapter_id, chapter_title, lesson_order, title,
                             is_free, markdown_content, content_hash, estimated_minutes, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                        ON CONFLICT (course_id, chapter_id, lesson_order)
                        DO UPDATE SET
                            chapter_title = EXCLUDED.chapter_title,
                            title = EXCLUDED.title,
                            is_free = EXCLUDED.is_free,
                            markdown_content = EXCLUDED.markdown_content,
                            content_hash = EXCLUDED.content_hash,
                            estimated_minutes = EXCLUDED.estimated_minutes,
                            updated_at = NOW()
                        RETURNING id
                        """,
                        (
                            course_id,
                            ch_id,
                            item.chapter_title,
                            item.lesson_order,
                            item.title,
                            is_free,
                            item.markdown_content,
                            c_hash,
                            item.estimated_minutes,
                        ),
                    )
                    lesson_id = int(cur.fetchone()["id"])

                    cur.execute(
                        """
                        INSERT INTO rag_ingest_jobs
                            (course_id, lesson_id, job_type, parent_job_id, file_name,
                             status, created_at, updated_at)
                        VALUES (%s, %s, 'LESSON_SYNC', %s, %s, 'PENDING', NOW(), NOW())
                        RETURNING id
                        """,
                        (
                            course_id,
                            lesson_id,
                            job_id,
                            f"{item.chapter_title} / {item.title}"[:250],
                        ),
                    )
                    child_job_id = int(cur.fetchone()["id"])

                    created_lessons.append({"lessonId": lesson_id, "jobId": child_job_id, "title": item.title})
                    fanout_events.append(
                        {
                            "event": "course.doc.updated",
                            "msgId": f"book:{job_id}:lesson:{child_job_id}",
                            "traceId": get_current_trace_id(),
                            "courseId": course_id,
                            "lessonId": lesson_id,
                            "jobId": child_job_id,
                            "parentJobId": job_id,
                            "force": True,
                        }
                    )

                cur.execute(
                    """
                    UPDATE rag_ingest_jobs
                    SET status = 'EMBEDDING',
                        total_lessons = %s,
                        processed_lessons = 0,
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (len(created_lessons), job_id),
                )

                for event in fanout_events:
                    cur.execute(
                        """INSERT INTO outbox_events(event_id,exchange_name,routing_key,payload)
                           VALUES (%s,%s,%s,%s::jsonb)
                           ON CONFLICT (event_id) DO NOTHING""",
                        (event["msgId"], settings.rabbit_exchange, event["event"],
                         json.dumps(event, ensure_ascii=False)),
                    )

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        logger.info(
            "Book import fanned out course_id=%s parent_job=%s lessons=%d mode=%s (%dms)",
            course_id,
            job_id,
            len(created_lessons),
            mode,
            elapsed_ms,
        )
        return {
            "courseId": course_id,
            "jobId": job_id,
            "status": "fanned_out",
            "totalLessons": len(created_lessons),
            "dispatchStatus": "QUEUED",
            "elapsedMs": elapsed_ms,
        }
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        if _delivery_conn.get() is not None:
            raise
        _update_job(job_id, "FAILED", 0, elapsed_ms, str(exc))
        raise


def sync_user_note(note_id: int) -> Dict[str, Any]:
    """Ingest a user's personal note / wrong question with strict owner_user_id private isolation."""
    t0 = time.perf_counter()
    with _job_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT n.id, n.user_id, n.course_id, n.lesson_id, n.note_type, n.title, n.content,
                       c.title AS course_title, l.chapter_id, l.title AS lesson_title
                FROM user_study_notes n
                JOIN courses c ON c.id = n.course_id
                JOIN lessons l ON l.id = n.lesson_id
                WHERE n.id = %s
                """,
                (note_id,),
            )
            note = cur.fetchone()
            if not note:
                cur.execute("DELETE FROM user_private_chunk WHERE note_id = %s", (note_id,))
                return {"noteId": note_id, "status": "deleted"}

            label = "个人错题本" if note["note_type"] == "WRONG_QUESTION" else "个人学习笔记"
            enriched = f"【{label} | {note['course_title']} > {note['lesson_title']} > {note['title']}】\n{note['content']}"
            try:
                vec = embedder.embed_texts([enriched])[0]
            except EmbeddingUnavailableError as exc:
                raise EmbeddingUnavailableError(
                    f"向量模型不可用，已暂停私有笔记向量入库：{exc}"
                ) from exc
            tsv_text = tokenize_for_tsv(enriched)
            c_hash = compute_content_hash(note["title"], False, note["content"])

            cur.execute(
                "DELETE FROM user_private_chunk WHERE owner_user_id = %s AND note_id = %s",
                (note["user_id"], note_id),
            )
            cur.execute(
                """
                INSERT INTO user_private_chunk
                    (owner_user_id, note_id, course_id, chapter_id, lesson_id, source_type,
                     section_title, content, content_hash, embedding, tsv,
                     embedding_model, chunk_version, index_version, updated_at)
                VALUES
                    (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, to_tsvector('simple', %s),
                     %s, %s, %s, NOW())
                """,
                (
                    note["user_id"],
                    note["id"],
                    note["course_id"],
                    note["chapter_id"],
                    note["lesson_id"],
                    note["note_type"],
                    note["title"],
                    enriched,
                    c_hash,
                    vec,
                    tsv_text,
                    embedder.model_version,
                    embedder.chunk_version,
                    embedder.index_version,
                ),
            )
            cur.execute("UPDATE user_study_notes SET synced = TRUE, updated_at = NOW() WHERE id = %s", (note_id,))

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    logger.info("Synced private note_id=%s owner=%s type=%s (%dms)", note_id, note["user_id"], note["note_type"], elapsed_ms)
    return {"noteId": note_id, "status": "synced", "ownerUserId": note["user_id"], "elapsedMs": elapsed_ms}


def delete_user_note_chunks(note_id: int) -> Dict[str, Any]:
    with _job_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM user_private_chunk WHERE note_id = %s", (note_id,))
            deleted = cur.rowcount
    return {"noteId": note_id, "status": "deleted", "deletedChunks": deleted}


def delete_lesson_chunks(lesson_id: int) -> Dict[str, Any]:
    with _job_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM course_knowledge_chunk WHERE lesson_id = %s", (lesson_id,))
            deleted = cur.rowcount
    return {"lessonId": lesson_id, "status": "deleted", "deletedChunks": deleted}


def sync_all_lessons(force: bool = False) -> Dict[str, Any]:
    t0 = time.perf_counter()
    with _job_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM lessons ORDER BY course_id, chapter_id, lesson_order")
            lesson_ids = [row["id"] for row in cur.fetchall()]
            cur.execute("SELECT id FROM user_study_notes WHERE synced = FALSE OR %s", (force,))
            note_ids = [row["id"] for row in cur.fetchall()]

    results: List[Dict[str, Any]] = []
    total_chunks = 0
    for lid in lesson_ids:
        r = sync_lesson(lid, force=force)
        results.append(r)
        total_chunks += r.get("chunks", 0)

    synced_notes = 0
    for nid in note_ids:
        sync_user_note(nid)
        synced_notes += 1

    return {
        "totalLessons": len(lesson_ids),
        "syncedChunks": total_chunks,
        "syncedNotes": synced_notes,
        "embedder": embedder.backend_name,
        "elapsedMs": int((time.perf_counter() - t0) * 1000),
        "details": results,
    }
