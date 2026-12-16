"""Idempotent PostgreSQL migration runner for Zhiyuan (local dev & CI).

Safe for both fresh empty databases and upgrading existing pre-tracking databases.
Never blindly replays already-applied migrations on an existing DB.

Usage:
  python infra/migrate.py
  python infra/migrate.py --dsn postgresql://zhiyuan:zhiyuan_password@localhost:5433/zhiyuan_rag
"""

import argparse
import os
import re
import sys
from pathlib import Path

import psycopg

INFRA_DIR = Path(__file__).resolve().parent
MIGRATIONS_DIR = INFRA_DIR / "migrations"


def _ensure_history_table(conn: psycopg.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS zhiyuan_schema_history (
            version    INT PRIMARY KEY,
            file_name  VARCHAR(128) NOT NULL DEFAULT '',
            applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        ALTER TABLE zhiyuan_schema_history
            ADD COLUMN IF NOT EXISTS file_name VARCHAR(128) NOT NULL DEFAULT '';
        """
    )


def _baseline_existing_db(conn: psycopg.Connection) -> list[int]:
    checks = [
        (1, "init.sql", "SELECT to_regclass('public.courses') IS NOT NULL"),
        (2, "02_v2_upgrade.sql", "SELECT to_regclass('public.user_study_notes') IS NOT NULL"),
        (
            3,
            "03_book_import.sql",
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='rag_ingest_jobs' AND column_name='parent_job_id')",
        ),
        (4, "04_enterprise_upgrade.sql", "SELECT to_regclass('public.outbox_events') IS NOT NULL"),
        (
            5,
            "05_schema_slimdown.sql",
            "SELECT to_regclass('public.courses') IS NOT NULL AND NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='courses' AND column_name='cover_theme')",
        ),
        (
            6,
            "06_drop_outbox_aggregate.sql",
            "SELECT to_regclass('public.outbox_events') IS NOT NULL AND NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='outbox_events' AND column_name='aggregate_type')",
        ),
        (
            7,
            "07_markdown_only_cleanup.sql",
            "SELECT to_regclass('public.rag_ingest_jobs') IS NOT NULL AND NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='rag_ingest_jobs' AND column_name='source_format')",
        ),
        (
            8,
            "08_sentence_window_upgrade.sql",
            "SELECT to_regclass('public.course_knowledge_parent') IS NULL AND EXISTS (SELECT 1 FROM pg_indexes WHERE tablename='course_knowledge_chunk' AND indexname='idx_chunk_lesson_idx')",
        ),
        (
            9,
            "09_auth_password_and_roles.sql",
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='users' AND column_name='password_hash')",
        ),
        (10, "10_delivery_and_progress.sql", "SELECT to_regclass('public.progress_receipts') IS NOT NULL"),
        (
            11,
            "11_review_hardening.sql",
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='user_lesson_progress' AND column_name='latest_read_percent')",
        ),
    ]
    baselined: list[int] = []
    for ver, fname, query in checks:
        if conn.execute(query).fetchone()[0]:
            conn.execute(
                """
                INSERT INTO zhiyuan_schema_history(version, file_name)
                VALUES (%s, %s) ON CONFLICT (version) DO UPDATE SET file_name = EXCLUDED.file_name
                """,
                (ver, fname),
            )
            baselined.append(ver)
    return baselined


def migrate(dsn: str) -> list[int]:
    applied_now: list[int] = []
    with psycopg.connect(dsn, autocommit=True) as conn:
        _ensure_history_table(conn)
        has_courses = conn.execute("SELECT to_regclass('public.courses') IS NOT NULL").fetchone()[0]
        history_count = conn.execute("SELECT COUNT(*) FROM zhiyuan_schema_history").fetchone()[0]

        if not has_courses:
            print("[migrate] Fresh empty database detected. Applying init.sql (v1)...")
            conn.execute((INFRA_DIR / "init.sql").read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (1, 'init.sql') ON CONFLICT (version) DO NOTHING"
            )
            applied_now.append(1)
        elif history_count == 0:
            baselined = _baseline_existing_db(conn)
            print(f"[migrate] Existing database detected. Baselined versions: {baselined}")

        applied_versions = {
            row[0] for row in conn.execute("SELECT version FROM zhiyuan_schema_history").fetchall()
        }

        migration_files = sorted(MIGRATIONS_DIR.glob("[0-9][0-9]_*.sql"))
        for path in migration_files:
            m = re.match(r"^(\d+)_", path.name)
            if not m:
                continue
            ver = int(m.group(1))
            if ver in applied_versions:
                print(f"[migrate] Skipping v{ver} ({path.name}): already applied.")
                continue
            print(f"[migrate] Applying v{ver}: {path.name}...")
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute(
                """
                INSERT INTO zhiyuan_schema_history(version, file_name)
                VALUES (%s, %s) ON CONFLICT (version) DO UPDATE SET file_name = EXCLUDED.file_name
                """,
                (ver, path.name),
            )
            applied_now.append(ver)

        rows = conn.execute(
            "SELECT version, file_name FROM zhiyuan_schema_history ORDER BY version"
        ).fetchall()
        print(f"[migrate] Current schema version: v{rows[-1][0] if rows else 0} ({len(rows)} applied)")
    return applied_now


def main() -> int:
    default_dsn = os.getenv(
        "ZHIYUAN_ADMIN_DSN",
        "postgresql://zhiyuan:zhiyuan_password@localhost:5433/zhiyuan_rag",
    )
    parser = argparse.ArgumentParser(description="Run Zhiyuan idempotent database migrations.")
    parser.add_argument("--dsn", default=default_dsn, help="PostgreSQL superuser/owner DSN")
    args = parser.parse_args()
    migrate(args.dsn)
    return 0


if __name__ == "__main__":
    sys.exit(main())
