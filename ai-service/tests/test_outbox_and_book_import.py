from contextlib import contextmanager
from dataclasses import dataclass
from unittest.mock import patch

import pytest

from app.rag import ingest


@dataclass
class _FakeParsedLesson:
    chapter_id: int
    chapter_title: str
    lesson_order: int
    title: str
    markdown_content: str
    estimated_minutes: int = 6


class _InMemoryBookDb:
    """Transactional in-memory stub verifying single-tx delivery, idempotency, and outbox fanout."""

    def __init__(self):
        self.consumed: set[str] = set()
        self.lessons: list[dict] = []
        self.jobs: dict[int, dict] = {
            501: {"id": 501, "course_id": 10, "job_type": "BOOK_IMPORT", "total_lessons": 0, "status": "PENDING"}
        }
        self.outbox: dict[str, dict] = {}
        self._next_lesson_id = 1000
        self._next_job_id = 600

    def snapshot(self):
        return (
            set(self.consumed),
            [dict(x) for x in self.lessons],
            {k: dict(v) for k, v in self.jobs.items()},
            {k: dict(v) for k, v in self.outbox.items()},
            self._next_lesson_id,
            self._next_job_id,
        )

    def restore(self, snap):
        self.consumed, self.lessons, self.jobs, self.outbox, self._next_lesson_id, self._next_job_id = snap

    def conn_factory(self):
        db = self

        class FakeCursor:
            def __init__(self, conn):
                self._conn = conn
                self._result = None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, sql, params=None):
                s = " ".join(sql.split())
                self._result = None
                if s.startswith("INSERT INTO mq_consumed_log"):
                    msg_id = params[0]
                    if msg_id not in db.consumed:
                        db.consumed.add(msg_id)
                        self._result = {"msg_id": msg_id}
                elif "pg_advisory_xact_lock" in s:
                    self._result = {"pg_advisory_xact_lock": ""}
                elif s.startswith("SELECT total_lessons FROM rag_ingest_jobs"):
                    job = db.jobs.get(params[0])
                    self._result = dict(job) if job and job["course_id"] == params[1] else None
                elif "SELECT COALESCE(MAX(chapter_id), 0) AS max_ch" in s:
                    max_ch = max((x["chapter_id"] for x in db.lessons if x["course_id"] == params[0]), default=0)
                    self._result = {"max_ch": max_ch}
                elif s.startswith("INSERT INTO lessons"):
                    db._next_lesson_id += 1
                    lid = db._next_lesson_id
                    db.lessons.append({
                        "id": lid,
                        "course_id": params[0],
                        "chapter_id": params[1],
                        "chapter_title": params[2],
                        "lesson_order": params[3],
                        "title": params[4],
                    })
                    self._result = {"id": lid}
                elif s.startswith("INSERT INTO rag_ingest_jobs"):
                    db._next_job_id += 1
                    jid = db._next_job_id
                    db.jobs[jid] = {
                        "id": jid,
                        "course_id": params[0],
                        "lesson_id": params[1],
                        "parent_job_id": params[2],
                        "job_type": "LESSON_SYNC",
                        "status": "PENDING",
                    }
                    self._result = {"id": jid}
                elif s.startswith("UPDATE rag_ingest_jobs SET status = 'EMBEDDING'"):
                    db.jobs[params[1]]["total_lessons"] = params[0]
                    db.jobs[params[1]]["status"] = "EMBEDDING"
                elif s.startswith("INSERT INTO outbox_events"):
                    ev_id = params[0]
                    if ev_id not in db.outbox:
                        db.outbox[ev_id] = {
                            "event_id": ev_id,
                            "exchange_name": params[1],
                            "routing_key": params[2],
                            "payload": params[3],
                        }
                return self

            def fetchone(self):
                return self._result

        class FakeConn:
            def __init__(self):
                self._snap = db.snapshot()
                self.committed = False

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                if exc_type is not None and not self.committed:
                    db.restore(self._snap)
                return False

            def execute(self, sql, params=None):
                cur = FakeCursor(self)
                cur.execute(sql, params)
                return cur

            def cursor(self):
                return FakeCursor(self)

            def commit(self):
                self.committed = True

        @contextmanager
        def _ctx():
            with FakeConn() as conn:
                yield conn

        return _ctx


def test_book_import_append_duplicate_delivery_is_strictly_idempotent():
    db = _InMemoryBookDb()
    parsed = [
        _FakeParsedLesson(1, "第一章", 1, "1.1 幂等原理", "# 幂等"),
        _FakeParsedLesson(2, "第二章", 1, "2.1 本地消息表", "# Outbox"),
    ]

    with (
        patch("app.rag.ingest.get_pg_conn", db.conn_factory()),
        patch("app.rag.ingest.parse_book_to_lessons", return_value=parsed),
    ):
        # 1st delivery succeeds and commits lessons, child jobs, outbox rows, and inbox receipt in ONE tx
        with ingest.delivery("book-msg-501", "course.book.import") as claimed:
            assert claimed is True
            res1 = ingest.import_book(course_id=10, job_id=501, file_path="book.md", import_mode="APPEND")

        assert res1["status"] == "fanned_out"
        assert len(db.lessons) == 2
        assert len(db.outbox) == 2
        assert set(db.outbox.keys()) == {"book:501:lesson:601", "book:501:lesson:602"}

        # 2nd delivery (simulating crash after commit before AMQP ACK -> RabbitMQ redelivery)
        with ingest.delivery("book-msg-501", "course.book.import") as claimed_again:
            assert claimed_again is False
        assert len(db.lessons) == 2

        # 3rd delivery with a DIFFERENT msg_id but SAME job_id -> job-level atomic guard prevents APPEND duplication
        with ingest.delivery("book-msg-501-retry", "course.book.import") as claimed_new_id:
            assert claimed_new_id is True
            res3 = ingest.import_book(course_id=10, job_id=501, file_path="book.md", import_mode="APPEND")
        assert res3["status"] == "already_imported"
        assert len(db.lessons) == 2
        assert len(db.outbox) == 2


def test_delivery_rolls_back_inbox_and_writes_atomically_on_transient_failure():
    db = _InMemoryBookDb()

    with (
        patch("app.rag.ingest.get_pg_conn", db.conn_factory()),
        patch("app.rag.ingest.parse_book_to_lessons", side_effect=RuntimeError("transient disk read error")),
    ):
        with pytest.raises(RuntimeError):
            with ingest.delivery("book-msg-fail", "course.book.import") as claimed:
                assert claimed is True
                ingest.import_book(course_id=10, job_id=501, file_path="book.md", import_mode="APPEND")

    # Because delivery failed before commit, mq_consumed_log must NOT retain the msg_id
    assert "book-msg-fail" not in db.consumed
    assert len(db.lessons) == 0
    assert len(db.outbox) == 0
