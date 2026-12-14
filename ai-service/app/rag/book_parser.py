import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple

logger = logging.getLogger(__name__)

CHAPTER_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百千万\d]+章|Chapter\s+\d+|CHAPTER\s+\d+)\s*[:：.\-—]?\s*(.*)$"
)
LESSON_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百千万\d]+节|\d+\.\d+(?:\.\d+)?)\s*[:：.\-—]?\s*(.+)$"
)


@dataclass
class ParsedBookLesson:
    chapter_id: int
    chapter_title: str
    lesson_order: int
    title: str
    markdown_content: str
    estimated_minutes: int = 8


def _estimate_minutes(text: str) -> int:
    chars = len(text.strip())
    return max(3, min(45, math.ceil(chars / 350)))


def _ensure_heading(title: str, body: str) -> str:
    cleaned = body.strip()
    if not cleaned:
        return f"# {title}\n\n（本节暂无正文内容）"
    if cleaned.startswith("#"):
        return cleaned
    return f"# {title}\n\n{cleaned}"


def _parse_markdown_book(text: str, default_chapter: str = "第 1 章：导入文档") -> List[ParsedBookLesson]:
    """
    Level 1 (Markdown headings):
    - `# `  -> Chapter boundary
    - `## ` -> Lesson boundary (preserves `###` inside lesson for Parent-Child chunking)
    """
    lines = text.splitlines()
    in_code = False
    chapters: List[Tuple[str, List[Tuple[str, List[str]]]]] = []

    current_chapter = default_chapter
    current_lessons: List[Tuple[str, List[str]]] = []
    current_lesson_title: str | None = None
    current_buf: List[str] = []

    def flush_lesson() -> None:
        nonlocal current_lesson_title, current_buf
        if current_lesson_title is not None:
            current_lessons.append((current_lesson_title, current_buf))
        elif any(line.strip() for line in current_buf):
            current_lessons.append((current_chapter, current_buf))
        current_lesson_title = None
        current_buf = []

    def flush_chapter() -> None:
        nonlocal current_lessons
        flush_lesson()
        if current_lessons:
            chapters.append((current_chapter, current_lessons))
            current_lessons = []

    has_h1 = False
    has_h2 = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if not in_code:
            if re.match(r"^#\s+.+$", stripped):
                has_h1 = True
            elif re.match(r"^##\s+.+$", stripped):
                has_h2 = True

    if not has_h1 and not has_h2:
        return []

    in_code = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            current_buf.append(line)
            continue

        if not in_code:
            m1 = re.match(r"^#\s+(.+)$", stripped)
            if m1 and has_h2:
                flush_chapter()
                current_chapter = m1.group(1).strip()[:120]
                continue

            m2 = re.match(r"^##\s+(.+)$", stripped)
            if m2:
                flush_lesson()
                current_lesson_title = m2.group(1).strip()[:120]
                continue

            # If document only uses `# ` headings (no `##`), treat each `# ` as a lesson
            if m1 and not has_h2:
                flush_lesson()
                current_lesson_title = m1.group(1).strip()[:120]
                continue

        current_buf.append(line)

    flush_chapter()

    result: List[ParsedBookLesson] = []
    for ch_idx, (ch_title, les_list) in enumerate(chapters, start=1):
        for les_idx, (les_title, body_lines) in enumerate(les_list, start=1):
            md = _ensure_heading(les_title, "\n".join(body_lines))
            result.append(
                ParsedBookLesson(
                    chapter_id=ch_idx,
                    chapter_title=ch_title[:128],
                    lesson_order=les_idx,
                    title=les_title[:128],
                    markdown_content=md,
                    estimated_minutes=_estimate_minutes(md),
                )
            )
    return result


def _parse_regex_book(text: str) -> List[ParsedBookLesson]:
    """
    Level 2 (Regex fallback for Markdown without `#` headings):
    Detect `第X章` / `Chapter N` as chapters and `第X节` / `1.1 ...` as lessons.
    """
    lines = text.splitlines()
    chapters: List[Tuple[str, List[Tuple[str, List[str]]]]] = []
    current_chapter = "第 1 章：导入文档"
    current_lessons: List[Tuple[str, List[str]]] = []
    current_lesson_title: str | None = None
    current_buf: List[str] = []
    matched_headers = 0

    def flush_lesson() -> None:
        nonlocal current_lesson_title, current_buf
        if current_lesson_title is not None:
            current_lessons.append((current_lesson_title, current_buf))
        elif any(l.strip() for l in current_buf):
            current_lessons.append((current_chapter, current_buf))
        current_lesson_title = None
        current_buf = []

    def flush_chapter() -> None:
        nonlocal current_lessons
        flush_lesson()
        if current_lessons:
            chapters.append((current_chapter, current_lessons))
            current_lessons = []

    for line in lines:
        stripped = line.strip()
        if len(stripped) <= 80 and CHAPTER_RE.match(stripped):
            flush_chapter()
            current_chapter = stripped[:120]
            matched_headers += 1
            continue
        if len(stripped) <= 80 and LESSON_RE.match(stripped):
            flush_lesson()
            current_lesson_title = stripped[:120]
            matched_headers += 1
            continue
        current_buf.append(line)

    flush_chapter()
    if matched_headers < 2:
        return []

    result: List[ParsedBookLesson] = []
    for ch_idx, (ch_title, les_list) in enumerate(chapters, start=1):
        for les_idx, (les_title, body_lines) in enumerate(les_list, start=1):
            md = _ensure_heading(les_title, "\n".join(body_lines))
            result.append(
                ParsedBookLesson(
                    chapter_id=ch_idx,
                    chapter_title=ch_title[:128],
                    lesson_order=les_idx,
                    title=les_title[:128],
                    markdown_content=md,
                    estimated_minutes=_estimate_minutes(md),
                )
            )
    return result


def parse_book_to_lessons(file_path: str) -> List[ParsedBookLesson]:
    """3-level Markdown book parser: Headings (#/##) -> Regex (第X章/1.1) -> Fixed-length fallback."""
    raw_text = Path(file_path).read_text(encoding="utf-8", errors="ignore")
    md_lessons = _parse_markdown_book(raw_text)
    if md_lessons:
        logger.info("Markdown book parsed via Level 1 (Headings): %d lessons", len(md_lessons))
        return md_lessons

    regex_lessons = _parse_regex_book(raw_text)
    if regex_lessons:
        logger.info("Markdown book parsed via Level 2 (Regex): %d lessons", len(regex_lessons))
        return regex_lessons

    # Level 3 fallback for unstructured markdown: split every ~3000 chars
    stripped = raw_text.strip()
    if not stripped:
        return [
            ParsedBookLesson(
                chapter_id=1,
                chapter_title="第 1 章：导入文档",
                lesson_order=1,
                title="1.1 空文档",
                markdown_content="# 空文档\n\n文档内容为空。",
                estimated_minutes=3,
            )
        ]

    chunk_size = 3000
    fallback: List[ParsedBookLesson] = []
    for idx, pos in enumerate(range(0, len(stripped), chunk_size), start=1):
        part = stripped[pos : pos + chunk_size]
        l_title = f"1.{idx} 文档片段 {idx}"
        md = _ensure_heading(l_title, part)
        fallback.append(
            ParsedBookLesson(
                chapter_id=1,
                chapter_title="第 1 章：导入文档正文",
                lesson_order=idx,
                title=l_title,
                markdown_content=md,
                estimated_minutes=_estimate_minutes(md),
            )
        )
    return fallback
