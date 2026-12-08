"""Cold-start CLI script to ingest all lessons into PostgreSQL pgvector."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag.ingest import sync_all_lessons


if __name__ == "__main__":
    force = "--force" in sys.argv
    result = sync_all_lessons(force=force)
    print(json.dumps(result, ensure_ascii=False, indent=2))
