import json
import logging
import time
from typing import Any, Dict, List, Optional
import pika

from app.core.config import settings
from app.core.db import get_pg_conn
from app.rag.book_parser import parse_book_to_lessons
from app.rag.chunker import (
    chunk_markdown_parent_child,
    compute_content_hash,
    extract_pdf_to_markdown,
    tokenize_for_tsv,
)
from app.rag.embedder import embedder

logger = logging.getLogger(__name__)


def _update_job(
    job_id: Optional[int],
    status: str,
    parent_count: int = 0,
    child_count: int = 0,
    elapsed_ms: int = 0,
    error_message: str = "",
) -> None:
    if not job_id:
        return
    try:
        with get_pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE rag_ingest_jobs
                    SET status = %s, parent_count = %s, child_count = %s,
                        elapsed_ms = %s, error_message = %s, updated_at = NOW()
                    WHERE id = %s
                    """,
                    (status, parent_count, child_count, elapsed_ms, error_message[:500], job_id),
                )
                conn.commit()
    except Exception as exc:
        logger.warning("Failed updating rag_ingest_jobs id=%s: %s", job_id, exc)


def _refresh_parent_book_job(parent_job_id: Optional[int]) -> None:
    """Recompute BOOK_IMPORT parent job progress & terminal status from its LESSON_SYNC children."""
    if not parent_job_id:
        return
    try:
        with get_pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        COUNT(*) AS total,
                        COUNT(*) FILTER (WHERE status IN ('SUCCEEDED', 'FAILED')) AS done_cnt,
                        COUNT(*) FILTER (WHERE status = 'FAILED') AS failed_cnt,
                        COALESCE(SUM(parent_count), 0) AS total_parents,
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
                        parent_count = %s,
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
                        int(row["total_parents"]),
                        int(row["total_children"]),
                        int(row["total_elapsed"]),
                        err_msg,
                        parent_job_id,
                    ),
                )
                conn.commit()
    except Exception as exc:
        logger.warning("Failed refreshing parent book job id=%s: %s", parent_job_id, exc)


def _publish_fanout_events(events: List[Dict[str, Any]]) -> bool:
    """Publish fan-out course.doc.updated messages to RabbitMQ in a single connection."""
    if not events:
        return True
    try:
        credentials = pika.PlainCredentials(settings.rabbit_user, settings.rabbit_password)
        params = pika.ConnectionParameters(
            host=settings.rabbit_host,
            port=settings.rabbit_port,
            credentials=credentials,
            heartbeat=30,
        )
        conn = pika.BlockingConnection(params)
        ch = conn.channel()
        ch.exchange_declare(exchange=settings.rabbit_exchange, exchange_type="topic", durable=True)
        for ev in events:
            ch.basic_publish(
                exchange=settings.rabbit_exchange,
                routing_key="course.doc.updated",
                body=json.dumps(ev, ensure_ascii=False).encode("utf-8"),
                properties=pika.BasicProperties(
                    content_type="application/json",
                    delivery_mode=2,
                ),
            )
        conn.close()
        return True
    except Exception as exc:
        logger.warning("Fan-out MQ publish failed (%s), falling back to sequential sync", exc)
        return False


def sync_lesson(
    lesson_id: int,
    force: bool = False,
    job_id: Optional[int] = None,
    file_path: Optional[str] = None,
    source_format: Optional[str] = None,
    parent_job_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Idempotently parse, Parent-Child chunk, embed, and atomically replace chunks for one lesson."""
    t0 = time.perf_counter()
    try:
        _update_job(job_id, "PARSING")

        with get_pg_conn() as conn:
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
                    cur.execute("DELETE FROM course_knowledge_parent WHERE lesson_id = %s", (lesson_id,))
                    conn.commit()
                    _update_job(job_id, "SUCCEEDED", 0, 0, int((time.perf_counter() - t0) * 1000))
                    _refresh_parent_book_job(parent_job_id)
                    return {"lessonId": lesson_id, "status": "deleted", "parents": 0, "chunks": 0}

                markdown_content = lesson["markdown_content"]
                if file_path and source_format == "PDF":
                    markdown_content = extract_pdf_to_markdown(file_path)
                    cur.execute(
                        "UPDATE lessons SET markdown_content = %s, updated_at = NOW() WHERE id = %s",
                        (markdown_content, lesson_id),
                    )
                    conn.commit()

                content_hash = compute_content_hash(
                    lesson["title"],
                    bool(lesson["effective_is_free"]),
                    markdown_content,
                )

                if not force:
                    cur.execute(
                        """
                        SELECT content_hash, parent_id
                        FROM course_knowledge_chunk
                        WHERE lesson_id = %s
                        LIMIT 1
                        """,
                        (lesson_id,),
                    )
                    existing = cur.fetchone()
                    if existing and existing["content_hash"] == content_hash and existing["parent_id"] is not None:
                        elapsed_ms = int((time.perf_counter() - t0) * 1000)
                        _update_job(job_id, "SUCCEEDED", 0, 0, elapsed_ms)
                        _refresh_parent_book_job(parent_job_id)
                        return {
                            "lessonId": lesson_id,
                            "status": "skipped_idempotent",
                            "contentHash": content_hash,
                            "elapsedMs": elapsed_ms,
                        }

                parents = chunk_markdown_parent_child(
                    course_title=lesson["course_title"],
                    chapter_title=lesson["chapter_title"],
                    lesson_title=lesson["title"],
                    markdown_content=markdown_content,
                )

                _update_job(job_id, "EMBEDDING", len(parents), sum(len(p.children) for p in parents))

                all_child_texts = [c.content for p in parents for c in p.children]
                all_vectors = embedder.embed_texts(all_child_texts) if all_child_texts else []

                # Atomic replace within one transaction (only course chunks, preserve private user notes!)
                cur.execute(
                    "DELETE FROM course_knowledge_chunk WHERE lesson_id = %s",
                    (lesson_id,),
                )
                cur.execute("DELETE FROM course_knowledge_parent WHERE lesson_id = %s", (lesson_id,))

                vec_cursor = 0
                total_children = 0
                for p in parents:
                    cur.execute(
                        """
                        INSERT INTO course_knowledge_parent
                            (course_id, chapter_id, lesson_id, is_free, section_title,
                             content, content_hash, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
                        RETURNING id
                        """,
                        (
                            lesson["course_id"],
                            lesson["chapter_id"],
                            lesson["id"],
                            bool(lesson["effective_is_free"]),
                            p.section_title,
                            p.parent_content,
                            content_hash,
                        ),
                    )
                    parent_id = cur.fetchone()["id"]

                    for chunk in p.children:
                        vec = all_vectors[vec_cursor]
                        vec_cursor += 1
                        cur.execute(
                            """
                            INSERT INTO course_knowledge_chunk
                                (course_id, chapter_id, lesson_id, is_free, section_title,
                                 chunk_index, content, content_hash, embedding, tsv,
                                 parent_id, updated_at)
                            VALUES
                                (%s, %s, %s, %s, %s, %s, %s, %s, %s, to_tsvector('simple', %s),
                                 %s, NOW())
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
                                parent_id,
                            ),
                        )
                        total_children += 1

                cur.execute("UPDATE lessons SET content_hash = %s WHERE id = %s", (content_hash, lesson_id))
                conn.commit()

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        _update_job(job_id, "SUCCEEDED", len(parents), total_children, elapsed_ms)
        _refresh_parent_book_job(parent_job_id)
        logger.info(
            "Synced lesson_id=%s parents=%s children=%s elapsed=%dms",
            lesson_id,
            len(parents),
            total_children,
            elapsed_ms,
        )
        return {
            "lessonId": lesson_id,
            "status": "synced",
            "parents": len(parents),
            "chunks": total_children,
            "contentHash": content_hash,
            "embedder": embedder.backend_name,
            "elapsedMs": elapsed_ms,
        }
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        _update_job(job_id, "FAILED", 0, 0, elapsed_ms, str(exc))
        _refresh_parent_book_job(parent_job_id)
        raise


def import_book(
    course_id: int,
    job_id: int,
    file_path: str,
    source_format: str = "PDF",
    import_mode: str = "APPEND",
    free_first_lesson: bool = True,
) -> Dict[str, Any]:
    """
    Whole-book import pipeline:
      1. Parse book into chapters & lessons (3-level parser: TOC -> Regex/MD -> Fixed-page).
      2. Persist lessons atomically in PostgreSQL (REPLACE or APPEND).
      3. Create LESSON_SYNC child jobs & fan out `course.doc.updated` messages to RabbitMQ.
    """
    t0 = time.perf_counter()
    try:
        _update_job(job_id, "PARSING")
        parsed_lessons = parse_book_to_lessons(file_path, source_format)
        if not parsed_lessons:
            raise ValueError("未从上传文档中解析出任何有效章节或小节内容")

        fanout_events: List[Dict[str, Any]] = []
        created_lessons: List[Dict[str, Any]] = []
        mode = (import_mode or "APPEND").upper()

        with get_pg_conn() as conn:
            with conn.cursor() as cur:
                if mode == "REPLACE":
                    # Preserve user private notes; clean old course chunks, parents, and lessons
                    cur.execute(
                        "DELETE FROM course_knowledge_chunk WHERE course_id = %s",
                        (course_id,),
                    )
                    cur.execute("DELETE FROM course_knowledge_parent WHERE course_id = %s", (course_id,))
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
                             source_format, status, created_at, updated_at)
                        VALUES (%s, %s, 'LESSON_SYNC', %s, %s, %s, 'PENDING', NOW(), NOW())
                        RETURNING id
                        """,
                        (
                            course_id,
                            lesson_id,
                            job_id,
                            f"{item.chapter_title} / {item.title}"[:250],
                            source_format,
                        ),
                    )
                    child_job_id = int(cur.fetchone()["id"])

                    created_lessons.append({"lessonId": lesson_id, "jobId": child_job_id, "title": item.title})
                    fanout_events.append(
                        {
                            "event": "course.doc.updated",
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
                conn.commit()

        published = _publish_fanout_events(fanout_events)
        if not published:
            # Graceful fallback if RabbitMQ publish fails: run sequentially
            for ev in fanout_events:
                try:
                    sync_lesson(
                        lesson_id=ev["lessonId"],
                        force=True,
                        job_id=ev["jobId"],
                        parent_job_id=job_id,
                    )
                except Exception as exc:
                    logger.warning("Fallback sync failed for lesson=%s: %s", ev["lessonId"], exc)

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
            "mqPublished": published,
            "elapsedMs": elapsed_ms,
        }
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        _update_job(job_id, "FAILED", 0, 0, elapsed_ms, str(exc))
        raise


def sync_user_note(note_id: int) -> Dict[str, Any]:
    """Ingest a user's personal note / wrong question with strict owner_user_id private isolation."""
    t0 = time.perf_counter()
    with get_pg_conn() as conn:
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
                conn.commit()
                return {"noteId": note_id, "status": "deleted"}

            label = "个人错题本" if note["note_type"] == "WRONG_QUESTION" else "个人学习笔记"
            enriched = f"【{label} | {note['course_title']} > {note['lesson_title']} > {note['title']}】\n{note['content']}"
            vec = embedder.embed_texts([enriched])[0]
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
                     section_title, content, content_hash, embedding, tsv, updated_at)
                VALUES
                    (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, to_tsvector('simple', %s), NOW())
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
                ),
            )
            cur.execute("UPDATE user_study_notes SET synced = TRUE, updated_at = NOW() WHERE id = %s", (note_id,))
            conn.commit()

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    logger.info("Synced private note_id=%s owner=%s type=%s (%dms)", note_id, note["user_id"], note["note_type"], elapsed_ms)
    return {"noteId": note_id, "status": "synced", "ownerUserId": note["user_id"], "elapsedMs": elapsed_ms}


def delete_user_note_chunks(note_id: int) -> Dict[str, Any]:
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM user_private_chunk WHERE note_id = %s", (note_id,))
            deleted = cur.rowcount
            conn.commit()
    return {"noteId": note_id, "status": "deleted", "deletedChunks": deleted}


def delete_lesson_chunks(lesson_id: int) -> Dict[str, Any]:
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM course_knowledge_chunk WHERE lesson_id = %s", (lesson_id,))
            deleted = cur.rowcount
            cur.execute("DELETE FROM course_knowledge_parent WHERE lesson_id = %s", (lesson_id,))
            conn.commit()
    return {"lessonId": lesson_id, "status": "deleted", "deletedChunks": deleted}


def sync_all_lessons(force: bool = False) -> Dict[str, Any]:
    t0 = time.perf_counter()
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM lessons ORDER BY course_id, chapter_id, lesson_order")
            lesson_ids = [row["id"] for row in cur.fetchall()]
            cur.execute("SELECT id FROM user_study_notes WHERE synced = FALSE OR %s", (force,))
            note_ids = [row["id"] for row in cur.fetchall()]

    results: List[Dict[str, Any]] = []
    total_chunks = 0
    total_parents = 0
    for lid in lesson_ids:
        r = sync_lesson(lid, force=force)
        results.append(r)
        total_chunks += r.get("chunks", 0)
        total_parents += r.get("parents", 0)

    synced_notes = 0
    for nid in note_ids:
        sync_user_note(nid)
        synced_notes += 1

    return {
        "totalLessons": len(lesson_ids),
        "syncedParents": total_parents,
        "syncedChunks": total_chunks,
        "syncedNotes": synced_notes,
        "embedder": embedder.backend_name,
        "elapsedMs": int((time.perf_counter() - t0) * 1000),
        "details": results,
    }
