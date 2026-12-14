import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Tuple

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
    Level 2 (Markdown):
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
    Level 2 (Regex for TXT / no-TOC PDF):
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


def _extract_pdf_toc_entries(reader: Any) -> List[Tuple[int, str, int]]:
    """Extract flattened (level, title, 0-based page_index) entries from pypdf outline."""
    entries: List[Tuple[int, str, int]] = []

    def walk(items: Any, level: int) -> None:
        for item in items:
            if isinstance(item, list):
                walk(item, level + 1)
            else:
                try:
                    title = str(getattr(item, "title", "") or "").strip()
                    page_idx = reader.get_destination_page_number(item)
                    if title and page_idx is not None and page_idx >= 0:
                        entries.append((level, title, int(page_idx)))
                except Exception:
                    continue

    outline = getattr(reader, "outline", None)
    if outline:
        walk(outline, 1)
    return entries


def _parse_pdf_book(file_path: str, pages_per_lesson_fallback: int = 6) -> List[ParsedBookLesson]:
    """
    3-level PDF book parser:
      Level 1: PDF TOC / Bookmarks (fitz if available, else pypdf outline)
      Level 2: Regex chapter/lesson detection on extracted text
      Level 3: Fixed-page chunking fallback (every N pages = 1 lesson)
    """
    from pypdf import PdfReader

    reader = PdfReader(str(Path(file_path)))
    page_texts: List[str] = [(page.extract_text() or "").strip() for page in reader.pages]
    total_pages = len(page_texts)
    if total_pages == 0:
        return [
            ParsedBookLesson(
                chapter_id=1,
                chapter_title="第 1 章：导入文档",
                lesson_order=1,
                title="1.1 空文档",
                markdown_content="# 空文档\n\n未能从 PDF 中提取到文本内容。",
                estimated_minutes=3,
            )
        ]

    # Level 1: Try PyMuPDF TOC first, then pypdf outline
    toc_entries: List[Tuple[int, str, int]] = []
    try:
        import fitz  # type: ignore

        with fitz.open(str(Path(file_path))) as doc:
            raw_toc = doc.get_toc() or []
            for lvl, title, page_1based in raw_toc:
                if title and page_1based >= 1:
                    toc_entries.append((int(lvl), str(title).strip(), int(page_1based) - 1))
    except Exception:
        toc_entries = _extract_pdf_toc_entries(reader)

    if len(toc_entries) >= 2:
        # Build (chapter_title, lesson_title, start_page) sequence
        flat_lessons: List[Tuple[int, str, int, str, int]] = []
        current_ch_id = 0
        current_ch_title = "第 1 章：导论"
        lesson_order = 0

        has_level2 = any(lvl >= 2 for lvl, _, _ in toc_entries)
        for idx, (lvl, title, start_page) in enumerate(toc_entries):
            if lvl == 1 and has_level2:
                # Check if next entry is also level 1 (chapter with no sub-lessons)
                next_is_sub = idx + 1 < len(toc_entries) and toc_entries[idx + 1][0] >= 2
                current_ch_id += 1
                current_ch_title = title[:128]
                lesson_order = 0
                if not next_is_sub:
                    lesson_order = 1
                    flat_lessons.append((current_ch_id, current_ch_title, lesson_order, title[:128], start_page))
            else:
                if current_ch_id == 0:
                    current_ch_id = 1
                lesson_order += 1
                flat_lessons.append((current_ch_id, current_ch_title, lesson_order, title[:128], start_page))

        if flat_lessons:
            parsed: List[ParsedBookLesson] = []
            for i, (ch_id, ch_title, l_order, l_title, start_p) in enumerate(flat_lessons):
                end_p = flat_lessons[i + 1][4] if i + 1 < len(flat_lessons) else total_pages
                if end_p <= start_p:
                    end_p = min(start_p + 1, total_pages)
                slice_pages = []
                for p in range(max(0, start_p), min(end_p, total_pages)):
                    if page_texts[p]:
                        slice_pages.append(f"### 第 {p + 1} 页\n\n{page_texts[p]}")
                body = "\n\n".join(slice_pages)
                md = _ensure_heading(l_title, body)
                parsed.append(
                    ParsedBookLesson(
                        chapter_id=ch_id,
                        chapter_title=ch_title,
                        lesson_order=l_order,
                        title=l_title,
                        markdown_content=md,
                        estimated_minutes=_estimate_minutes(md),
                    )
                )
            logger.info("PDF parsed via Level 1 (TOC): %d lessons", len(parsed))
            return parsed

    # Level 2: Regex chapter/lesson splitting on full extracted text
    full_text = "\n\n".join(t for t in page_texts if t)
    regex_lessons = _parse_regex_book(full_text)
    if regex_lessons:
        logger.info("PDF parsed via Level 2 (Regex): %d lessons", len(regex_lessons))
        return regex_lessons

    # Level 3: Fixed-page fallback
    fallback: List[ParsedBookLesson] = []
    step = max(1, pages_per_lesson_fallback)
    for idx, start_p in enumerate(range(0, total_pages, step), start=1):
        end_p = min(start_p + step, total_pages)
        sections = [
            f"### 第 {p + 1} 页\n\n{page_texts[p]}"
            for p in range(start_p, end_p)
            if page_texts[p]
        ]
        l_title = f"1.{idx} 第 {start_p + 1}-{end_p} 页"
        md = _ensure_heading(l_title, "\n\n".join(sections))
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
    logger.info("PDF parsed via Level 3 (Fixed-page fallback): %d lessons", len(fallback))
    return fallback


def parse_book_to_lessons(file_path: str, source_format: str) -> List[ParsedBookLesson]:
    """Unified 3-level book parser supporting PDF, MARKDOWN, and TEXT."""
    fmt = (source_format or "MARKDOWN").upper()
    if fmt == "PDF":
        return _parse_pdf_book(file_path)

    raw_text = Path(file_path).read_text(encoding="utf-8", errors="ignore")
    if fmt == "MARKDOWN":
        md_lessons = _parse_markdown_book(raw_text)
        if md_lessons:
            return md_lessons

    regex_lessons = _parse_regex_book(raw_text)
    if regex_lessons:
        return regex_lessons

    # Level 3 fallback for plain text / unstructured markdown: split every ~3000 chars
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
