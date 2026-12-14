import hashlib
import re
from dataclasses import dataclass
from typing import List
import jieba


@dataclass
class DocChunk:
    section_title: str
    chunk_index: int
    content: str
    tsv_text: str


STOPWORDS = {
    "什么", "怎么", "为什么", "如何", "哪些", "请问", "这里", "这个", "那个", "这种",
    "一下", "一个", "一些", "我们", "你们", "他们", "可以", "能够", "需要", "应该",
    "不是", "没有", "已经", "就是", "还是", "或者", "因为", "所以", "如果", "但是",
    "进行", "通过", "使用", "实现", "以及", "关于", "对于", "之前", "之后", "时候",
    "问题", "方法", "方式", "东西", "建议", "分析", "帮我", "总结", "一下", "解释",
}


def tokenize_for_tsv(text: str) -> str:
    """Segment Chinese (filtering stopwords) + preserve English/code identifiers for PG simple tsvector."""
    tokens: List[str] = []
    for seg in jieba.cut_for_search(text):
        seg = seg.strip().lower()
        if not seg or seg in STOPWORDS:
            continue
        if re.match(r"^[\w\u4e00-\u9fff\-]+$", seg):
            tokens.append(seg)
    for word in re.findall(r"[A-Za-z][A-Za-z0-9_\-]{1,}", text):
        tokens.append(word.lower())
    return " ".join(tokens)


def compute_content_hash(title: str, is_free: bool, markdown_content: str) -> str:
    raw = f"{title}|{str(is_free).lower()}|{markdown_content}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _split_preserving_code_blocks(body: str, max_chars: int = 260, overlap: int = 40) -> List[str]:
    """Split section text into tight child chunks (~220-280 chars) without breaking fenced code blocks."""
    pattern = re.compile(r"(```[\s\S]*?```)", re.MULTILINE)
    parts = [p.strip() for p in pattern.split(body) if p and p.strip()]

    units: List[str] = []
    for part in parts:
        if part.startswith("```"):
            units.append(part)
        else:
            for para in re.split(r"\n{2,}", part):
                para = para.strip()
                if not para:
                    continue
                if len(para) <= max_chars:
                    units.append(para)
                else:
                    # Split long paragraph by Chinese/English sentence boundaries
                    sentences = re.split(r"(?<=[。！？.!?\n])", para)
                    buf = ""
                    for sent in sentences:
                        if not sent:
                            continue
                        if len(buf) + len(sent) <= max_chars:
                            buf += sent
                        else:
                            if buf.strip():
                                units.append(buf.strip())
                            buf = sent
                    if buf.strip():
                        units.append(buf.strip())

    chunks: List[str] = []
    current = ""
    for unit in units:
        if not current:
            current = unit
            continue
        if len(current) + len(unit) + 2 <= max_chars:
            current = f"{current}\n\n{unit}"
        else:
            chunks.append(current)
            tail = ""
            if not current.endswith("```") and len(current) > overlap:
                tail = current[-overlap:]
            current = f"{tail}\n{unit}".strip() if tail and not unit.startswith("```") else unit
    if current:
        chunks.append(current)
    return chunks


def chunk_markdown(
    course_title: str,
    chapter_title: str,
    lesson_title: str,
    markdown_content: str,
) -> List[DocChunk]:
    """
    Markdown section-aware chunking for Sentence Window Retrieval:
    - Splits along `#`/`##`/`###` headings while respecting fenced code blocks.
    - Produces sequential ~260-char chunks with 40-char overlap and monotonic `chunk_index`
      so retrieval can dynamically expand `[idx - W, idx + W]` around any matched chunk.
    """
    lines = markdown_content.splitlines()
    raw_sections: List[tuple[str, str]] = []
    current_title = lesson_title
    buf: List[str] = []
    in_code = False

    for line in lines:
        if line.strip().startswith("```"):
            in_code = not in_code
            buf.append(line)
            continue
        if not in_code:
            m = re.match(r"^(#{1,3})\s+(.+)$", line.strip())
            if m:
                body_text = "\n".join(buf).strip()
                if body_text:
                    raw_sections.append((current_title, body_text))
                current_title = m.group(2).strip()[:250]
                buf = []
                continue
        buf.append(line)

    tail_body = "\n".join(buf).strip()
    if tail_body:
        raw_sections.append((current_title, tail_body))

    chunks: List[DocChunk] = []
    global_idx = 0
    for sec_title, body in raw_sections:
        header = f"【{course_title} > {chapter_title} > {lesson_title} > {sec_title}】"
        sub_chunks = _split_preserving_code_blocks(body, max_chars=260, overlap=40)
        for sub in sub_chunks:
            enriched = f"{header}\n{sub}"
            chunks.append(
                DocChunk(
                    section_title=sec_title,
                    chunk_index=global_idx,
                    content=enriched,
                    tsv_text=tokenize_for_tsv(enriched),
                )
            )
            global_idx += 1
    return chunks
