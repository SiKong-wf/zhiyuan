import logging
import time
from typing import Any, Dict, List, Optional

from app.core.db import get_pg_conn
from app.rag.chunker import (
    chunk_markdown_parent_child,
    compute_content_hash,
    extract_pdf_to_markdown,
    slugify_heading,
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


def sync_lesson(
    lesson_id: int,
    force: bool = False,
    job_id: Optional[int] = None,
    file_path: Optional[str] = None,
    source_format: Optional[str] = None,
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
                    cur.execute("DELETE FROM course_knowledge_chunk WHERE lesson_id = %s AND owner_user_id IS NULL", (lesson_id,))
                    cur.execute("DELETE FROM course_knowledge_parent WHERE lesson_id = %s", (lesson_id,))
                    conn.commit()
                    _update_job(job_id, "SUCCEEDED", 0, 0, int((time.perf_counter() - t0) * 1000))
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
                        WHERE lesson_id = %s AND owner_user_id IS NULL
                        LIMIT 1
                        """,
                        (lesson_id,),
                    )
                    existing = cur.fetchone()
                    if existing and existing["content_hash"] == content_hash and existing["parent_id"] is not None:
                        elapsed_ms = int((time.perf_counter() - t0) * 1000)
                        _update_job(job_id, "SUCCEEDED", 0, 0, elapsed_ms)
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
                    "DELETE FROM course_knowledge_chunk WHERE lesson_id = %s AND owner_user_id IS NULL",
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
                             anchor_id, content, content_hash, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
                        RETURNING id
                        """,
                        (
                            lesson["course_id"],
                            lesson["chapter_id"],
                            lesson["id"],
                            bool(lesson["effective_is_free"]),
                            p.section_title,
                            p.anchor_id,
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
                                (course_id, chapter_id, lesson_id, is_free, section_title, anchor_id,
                                 chunk_index, content, content_hash, embedding, tsv,
                                 parent_id, owner_user_id, source_type, updated_at)
                            VALUES
                                (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, to_tsvector('simple', %s),
                                 %s, NULL, 'COURSE', NOW())
                            """,
                            (
                                lesson["course_id"],
                                lesson["chapter_id"],
                                lesson["id"],
                                bool(lesson["effective_is_free"]),
                                chunk.section_title,
                                chunk.anchor_id,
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
                cur.execute("DELETE FROM course_knowledge_chunk WHERE note_id = %s", (note_id,))
                conn.commit()
                return {"noteId": note_id, "status": "deleted"}

            label = "个人错题本" if note["note_type"] == "WRONG_QUESTION" else "个人学习笔记"
            enriched = f"【{label} | {note['course_title']} > {note['lesson_title']} > {note['title']}】\n{note['content']}"
            vec = embedder.embed_texts([enriched])[0]
            tsv_text = tokenize_for_tsv(enriched)
            c_hash = compute_content_hash(note["title"], False, note["content"])

            cur.execute("DELETE FROM course_knowledge_chunk WHERE note_id = %s", (note_id,))
            cur.execute(
                """
                INSERT INTO course_knowledge_chunk
                    (course_id, chapter_id, lesson_id, is_free, section_title, anchor_id,
                     chunk_index, content, content_hash, embedding, tsv,
                     parent_id, owner_user_id, source_type, note_id, updated_at)
                VALUES
                    (%s, %s, %s, FALSE, %s, %s, 0, %s, %s, %s, to_tsvector('simple', %s),
                     NULL, %s, %s, %s, NOW())
                """,
                (
                    note["course_id"],
                    note["chapter_id"],
                    note["lesson_id"],
                    note["title"],
                    slugify_heading(note["lesson_title"]),
                    enriched,
                    c_hash,
                    vec,
                    tsv_text,
                    note["user_id"],
                    note["note_type"],
                    note["id"],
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
            cur.execute("DELETE FROM course_knowledge_chunk WHERE note_id = %s", (note_id,))
            deleted = cur.rowcount
            conn.commit()
    return {"noteId": note_id, "status": "deleted", "deletedChunks": deleted}


def delete_lesson_chunks(lesson_id: int) -> Dict[str, Any]:
    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM course_knowledge_chunk WHERE lesson_id = %s AND owner_user_id IS NULL", (lesson_id,))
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
