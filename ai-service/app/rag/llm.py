from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple
from openai import AsyncOpenAI

from app.core.config import settings
from app.rag.retriever import LearnerContext

# Module-level AsyncOpenAI connection pool cache (avoids repeated TCP/TLS handshakes per request)
_client_cache: Dict[Tuple[str, str], AsyncOpenAI] = {}


def get_deepseek_async_client() -> AsyncOpenAI:
    key = (settings.deepseek_api_key, settings.deepseek_base_url)
    client = _client_cache.get(key)
    if client is None:
        client = AsyncOpenAI(
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            timeout=30.0,
        )
        _client_cache[key] = client
    return client


# 100% static base rules placed at the very start of the system message
# so DeepSeek Context Caching (KV-cache prefix reuse) hits across users and turns.
BASE_SYSTEM_RULES = """你是「知源」在线图文专栏平台的专属 AI 助教。请严格遵守以下准则：
1. **严格基于提供资料作答**：只允许依据用户消息中提供的【检索到的讲义与个人笔记】或【本节讲义正文】回答，严禁编造讲义中未提及的课程内容。若资料不足以回答全部问题，请如实说明边界。
2. **标注引用编号**：在回答中引用观点或代码时，请在句末标注 `[1]`、`[2]`，方便学员一键跳转原文高亮。若命中【个人错题/私有笔记】，请温柔提醒学员这是他之前记录的易错点或笔记。
3. **结合实时学情因材施教**：参考用户消息中的【学员实时学情】，解释时优先复用已学完的知识做类比，对尚未学到的概念先做通俗铺垫，不超纲堆砌术语。
4. **排版清晰**：善用小标题、要点列表和简短代码块，语气专业、温和、鼓励式。"""


INTENT_ADDONS: Dict[str, str] = {
    "GENERAL": "",
    "CONCEPT_QA": (
        "【回答风格偏好】先用 1~2 句话给出核心结论，再拆解底层原理与关键机制，"
        "尽量结合学员已学过的小节做类比。"
    ),
    "CHAPTER_REVIEW": (
        "【回答风格偏好】按知识脉络分模块系统梳理，优先使用对比表格或结构化要点清单，"
        "结尾提炼 2~3 个高频考点或易错提醒。"
    ),
    "SUMMARY": (
        "【回答风格偏好】你正在执行「本节一键总结」。请严格基于本节讲义正文输出精炼的结构化复盘："
        "① 本节解决的核心问题（2 句话内）→ ② 关键机制与实战要点（分点列出）→ ③ 2~3 个高频考点/易错坑点。"
        "引用本节要点时统一标注 `[1]`。"
    ),
    "CODE_EXPLAIN": (
        "【回答风格偏好】先说明这段代码或机制的核心职责，再对关键行/核心参数逐段拆解，"
        "最后补充 1~2 个生产环境常见踩坑点或边界条件。"
    ),
    "EXPLAIN_SIMPLE": (
        "【回答风格偏好】避免堆砌生僻术语，先用通俗的日常场景或工程类比把直觉讲透，"
        "再一步步映射回讲义中的专业概念，语言简明好懂。"
    ),
    "INTERVIEW_QA": (
        "【回答风格偏好】严格基于讲义内容提炼面试应对策略：给出 2~3 个面试官最常追问的角度，"
        "并按「结论先行 → 原理展开 → 落地细节」给出可直接复述的高分答题要点。"
    ),
}


# Pre-compiled static system prompts (zero dynamic interpolation => maximum KV-cache prefix hit rate)
SYSTEM_PROMPTS: Dict[str, str] = {
    intent: (f"{BASE_SYSTEM_RULES}\n\n{addon}" if addon else BASE_SYSTEM_RULES)
    for intent, addon in INTENT_ADDONS.items()
}


# Per-action compute & token budget table
ACTION_PROFILES: Dict[str, Dict[str, Any]] = {
    "SUMMARY": {
        "top_k": 0,
        "window_radius": 0,
        "rerank_top_n": 0,
        "history_turns": 0,
        "temperature": 0.20,
        "max_tokens": 900,
    },
    "CODE_EXPLAIN": {
        "top_k": 3,
        "window_radius": 1,
        "rerank_top_n": 6,
        "history_turns": 1,
        "temperature": 0.15,
        "max_tokens": 800,
    },
    "EXPLAIN_SIMPLE": {
        "top_k": 3,
        "window_radius": 1,
        "rerank_top_n": 6,
        "history_turns": 1,
        "temperature": 0.35,
        "max_tokens": 600,
    },
    "INTERVIEW_QA": {
        "top_k": 4,
        "window_radius": 1,
        "rerank_top_n": 8,
        "history_turns": 1,
        "temperature": 0.25,
        "max_tokens": 800,
    },
    "CHAPTER_REVIEW": {
        "top_k": 5,
        "window_radius": 2,
        "rerank_top_n": 12,
        "history_turns": 2,
        "temperature": 0.25,
        "max_tokens": 1100,
    },
    "CONCEPT_QA": {
        "top_k": 5,
        "window_radius": 2,
        "rerank_top_n": 15,
        "history_turns": 3,
        "temperature": 0.30,
        "max_tokens": 1200,
    },
    "GENERAL": {
        "top_k": 5,
        "window_radius": 2,
        "rerank_top_n": 15,
        "history_turns": 3,
        "temperature": 0.30,
        "max_tokens": 1200,
    },
}


def get_action_profile(intent: str) -> Dict[str, Any]:
    return ACTION_PROFILES.get(intent, ACTION_PROFILES["GENERAL"])


def get_system_prompt(intent: str = "GENERAL") -> str:
    return SYSTEM_PROMPTS.get(intent, SYSTEM_PROMPTS["GENERAL"])


def _format_learner_block(learner: LearnerContext) -> str:
    purchased_str = (
        "、".join(learner.purchased_course_titles)
        if learner.purchased_course_titles
        else "暂无已购付费课（仅可访问免费试读与个人笔记）"
    )
    completed_str = (
        "、".join(learner.completed_lesson_titles)
        if learner.completed_lesson_titles
        else "暂无已完成小节"
    )
    progress_stage = (
        "已读完"
        if learner.read_percent >= 90
        else ("已过半" if learner.read_percent >= 45 else "刚开始阅读")
    )
    current_str = (
        f"《{learner.current_course_title}》- {learner.current_lesson_title}（{progress_stage}"
        + (f"，当前位置：{learner.active_heading}" if learner.active_heading else "")
        + "）"
        if learner.current_lesson_title
        else "未定位到具体阅读小节"
    )
    return (
        "【学员实时学情】\n"
        f"- 已购课程：{purchased_str}\n"
        f"- 当前阅读：{current_str}\n"
        f"- 已学完小节：{completed_str}"
    )


def _format_context_chunks(chunks: List[Dict[str, Any]]) -> str:
    # Deduplicate overlapping Sentence Windows within the same lesson
    covered_windows: Dict[int, List[Tuple[int, int]]] = {}
    context_blocks: List[str] = []
    for idx, ch in enumerate(chunks, start=1):
        lid = int(ch["lesson_id"])
        wrange = ch.get("window_range")
        body = ch.get("llm_content") or ch["content"]
        if wrange is not None:
            lo, hi = wrange
            prev_ranges = covered_windows.setdefault(lid, [])
            if any(lo >= plo and hi <= phi for plo, phi in prev_ranges):
                body = ch["content"]
            else:
                prev_ranges.append((lo, hi))
        tag = "【个人错题/私有笔记】" if ch.get("owner_user_id") else "【课程讲义】"
        context_blocks.append(
            f"[{idx}] {tag} 来源：《{ch['course_title']}》 / {ch['lesson_title']} / {ch['section_title']}\n{body}"
        )
    return "\n\n---\n\n".join(context_blocks)


def build_rag_messages(
    learner: LearnerContext,
    chunks: List[Dict[str, Any]],
    query: str,
    history: Optional[List[Dict[str, str]]] = None,
    selected_text: Optional[str] = None,
    intent: str = "GENERAL",
    history_turns: Optional[int] = None,
) -> List[Dict[str, str]]:
    """
    Build cache-friendly message array:
      [0] Static system prompt (100% constant per intent => hits DeepSeek Context Cache)
      [1..k] Recent conversation history (prefix stays stable across multi-turn follow-ups)
      [-1] Dynamic learner snapshot + retrieved chunks + selected text + latest user query
    """
    profile = get_action_profile(intent)
    max_turns = profile["history_turns"] if history_turns is None else history_turns
    messages: List[Dict[str, str]] = [{"role": "system", "content": get_system_prompt(intent)}]

    if max_turns > 0 and history:
        for turn in history[-(max_turns * 2) :]:
            if turn.get("role") in ("user", "assistant") and turn.get("content"):
                messages.append({"role": turn["role"], "content": turn["content"][:800]})

    sections = [
        _format_learner_block(learner),
        f"【检索到的讲义与个人笔记】\n{_format_context_chunks(chunks)}",
    ]
    if selected_text and selected_text.strip():
        sections.append(f"【我在讲义中划词选中的内容】\n{selected_text.strip()}")
    sections.append(f"【我的问题】\n{query}")

    messages.append({"role": "user", "content": "\n\n".join(sections)})
    return messages


def _extract_cache_hit_tokens(usage: Any) -> int:
    direct = getattr(usage, "prompt_cache_hit_tokens", None)
    if direct is not None:
        return int(direct or 0)
    details = getattr(usage, "prompt_tokens_details", None)
    if details is not None:
        cached = getattr(details, "cached_tokens", None)
        if cached is not None:
            return int(cached or 0)
    return 0


async def _stream_chat_completion(
    messages: List[Dict[str, str]],
    temperature: float,
    max_tokens: int,
) -> AsyncGenerator[Dict[str, Any], None]:
    client = get_deepseek_async_client()
    stream = await client.chat.completions.create(
        model=settings.deepseek_model,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        stream=True,
        stream_options={"include_usage": True},
    )

    finished = False
    async for event in stream:
        if event.choices and event.choices[0].finish_reason:
            finished = event.choices[0].finish_reason == "stop"
        if event.choices and event.choices[0].delta and event.choices[0].delta.content:
            yield {"type": "delta", "content": event.choices[0].delta.content}
        if getattr(event, "usage", None):
            yield {
                "type": "usage",
                "prompt_tokens": event.usage.prompt_tokens or 0,
                "completion_tokens": event.usage.completion_tokens or 0,
                "cache_hit_tokens": _extract_cache_hit_tokens(event.usage),
            }
    if not finished:
        raise RuntimeError("Incomplete generation")


async def stream_deepseek_answer(
    learner: LearnerContext,
    chunks: List[Dict[str, Any]],
    query: str,
    history: Optional[List[Dict[str, str]]] = None,
    selected_text: Optional[str] = None,
    intent: str = "GENERAL",
) -> AsyncGenerator[Dict[str, Any], None]:
    profile = get_action_profile(intent)
    messages = build_rag_messages(
        learner=learner,
        chunks=chunks,
        query=query,
        history=history,
        selected_text=selected_text,
        intent=intent,
        history_turns=profile["history_turns"],
    )
    async for item in _stream_chat_completion(
        messages=messages,
        temperature=profile["temperature"],
        max_tokens=profile["max_tokens"],
    ):
        yield item


SUMMARY_MAX_CHARS = 6000


def build_truncation_notice(markdown: str, max_chars: int, scene_label: str = "摘要") -> Optional[Dict[str, Any]]:
    total = len(markdown or "")
    if total <= max_chars:
        return None
    return {
        "truncated": True,
        "originalChars": total,
        "usedChars": max_chars,
        "message": f"本节讲义共 {total} 字，当前{scene_label}仅基于前 {max_chars} 字生成，后半部分内容未纳入本次范围。",
    }


async def stream_lesson_summary(
    course_title: str,
    lesson_title: str,
    lesson_markdown: str,
    query: str = "请总结本节的核心要点与高频考点",
) -> AsyncGenerator[Dict[str, Any], None]:
    """L0 fast-path: summarize a lesson directly from its markdown without embedding/retrieval/rerank."""
    profile = get_action_profile("SUMMARY")
    user_content = (
        f"【本节讲义正文】\n"
        f"[1] 【课程讲义】 来源：《{course_title}》 / {lesson_title}\n"
        f"{lesson_markdown[:SUMMARY_MAX_CHARS]}\n\n"
        f"【我的问题】\n{query}"
    )
    messages = [
        {"role": "system", "content": get_system_prompt("SUMMARY")},
        {"role": "user", "content": user_content},
    ]
    async for item in _stream_chat_completion(
        messages=messages,
        temperature=profile["temperature"],
        max_tokens=profile["max_tokens"],
    ):
        yield item
