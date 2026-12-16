import json
import logging
import re
import time
from typing import Any, Dict, List

from app.core.config import settings
from app.rag.llm import get_deepseek_async_client

logger = logging.getLogger(__name__)

ANAPHORA_HINTS = (
    "这里",
    "这个",
    "这种",
    "那个",
    "第二种",
    "第一种",
    "它",
    "它们",
    "上面",
    "前面",
    "刚才",
    "继续",
    "展开",
    "再讲",
    "为什么会这样",
    "怎么实现",
    "举个例子",
)

SHORT_FOLLOWUP_MAX_LEN = 14


def _heuristic_intent(query: str) -> str:
    if any(k in query for k in ("总结", "复习", "回顾", "第 1", "第1", "前几章", "对比", "梳理")):
        return "CHAPTER_REVIEW"
    if any(k in query for k in ("代码", "示例", "怎么写", "报错", "语法", "源码", "脚本")):
        return "CODE_EXPLAIN"
    if any(k in query for k in ("面试", "怎么答", "八股", "追问")):
        return "INTERVIEW_QA"
    if any(k in query for k in ("通俗", "人话", "大白话", "类比", "太抽象")):
        return "EXPLAIN_SIMPLE"
    if any(k in query for k in ("为什么", "原理", "是什么", "机制", "区别")):
        return "CONCEPT_QA"
    return "GENERAL"


def should_trigger_llm_rewrite(
    query: str,
    history: List[Dict[str, str]],
    current_lesson_title: str = "",
) -> bool:
    """
    Only invoke LLM query rewriting when genuine context disambiguation is needed:
      1. The query contains anaphora / follow-up cues (with history or active lesson context), OR
      2. Multi-turn history exists AND the latest query is very short (< 14 chars).
    Self-contained follow-up questions bypass the extra LLM round-trip (0ms overhead).
    """
    q = query.strip()
    has_anaphora = any(h in q for h in ANAPHORA_HINTS)
    if history:
        return has_anaphora or len(q) < SHORT_FOLLOWUP_MAX_LEN
    return bool(current_lesson_title) and has_anaphora


async def rewrite_query_and_route(
    query: str,
    history: List[Dict[str, str]],
    current_lesson_title: str = "",
    selected_text: str = "",
) -> Dict[str, Any]:
    """
    Multi-turn Query Rewriting + Intent Routing with GENERAL fallback.
    Skips LLM rewrite (0ms overhead) when query is already self-contained.
    """
    t0 = time.perf_counter()
    needs_rewrite = should_trigger_llm_rewrite(query, history, current_lesson_title)

    if not needs_rewrite or not settings.deepseek_api_key:
        return {
            "rewrittenQuery": query,
            "intent": _heuristic_intent(query),
            "intentSource": "heuristic",
            "didRewrite": False,
            "rewriteMs": 0,
            "usage": {"promptTokens": 0, "completionTokens": 0, "usageMissing": False},
        }

    recent_turns = history[-4:]
    hist_lines = [
        f"{'学员' if m['role'] == 'user' else '助教'}：{m['content'][:220]}"
        for m in recent_turns
    ]
    hist_block = "\n".join(hist_lines) if hist_lines else "（首轮对话）"

    prompt = f"""你是检索词改写器。根据【对话历史】与【当前正在阅读小节】，把学员的最新提问改写为一个**脱离上下文也能精准检索课程讲义**的独立中文检索问句，并判断意图。
当前阅读小节：{current_lesson_title or '未知'}
划词内容：{selected_text[:120] if selected_text else '无'}
对话历史：
{hist_block}

最新提问：{query}

意图可选值：
- CONCEPT_QA：明确的概念或原理解析
- CHAPTER_REVIEW：章节总结、复习或横向对比
- CODE_EXPLAIN：代码/源码解读、语法或报错排查
- INTERVIEW_QA：面试考点与答题思路
- EXPLAIN_SIMPLE：要求通俗类比/大白话解释
- OUT_OF_SCOPE：明显与技术课程无关的日常闲聊（如天气、股票、做菜）
- GENERAL：复合问题或无法明确归入上述单一类别时，一律选 GENERAL

只输出严格 JSON，不要解释：
{{"rewritten_query": "改写后的独立检索词", "intent": "GENERAL"}}"""

    try:
        client = get_deepseek_async_client()
        resp = await client.chat.completions.create(
            model=settings.deepseek_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            max_tokens=160,
            timeout=8.0,
        )
        usage_obj = getattr(resp, "usage", None)
        usage_meta = {
            "promptTokens": int(getattr(usage_obj, "prompt_tokens", 0) or 0) if usage_obj else 0,
            "completionTokens": int(getattr(usage_obj, "completion_tokens", 0) or 0) if usage_obj else 0,
            "usageMissing": usage_obj is None,
        }
        raw = (resp.choices[0].message.content or "").strip()
        m = re.search(r"\{[\s\S]*\}", raw)
        if m:
            parsed = json.loads(m.group(0))
            rewritten = str(parsed.get("rewritten_query") or query).strip()
            intent = str(parsed.get("intent") or "GENERAL").strip()
            return {
                "rewrittenQuery": rewritten,
                "intent": intent,
                "intentSource": "llm_route",
                "didRewrite": rewritten != query,
                "rewriteMs": int((time.perf_counter() - t0) * 1000),
                "usage": usage_meta,
            }
    except Exception as exc:
        logger.warning("Query rewrite failed, falling back to original query: %s", exc)

    return {
        "rewrittenQuery": query,
        "intent": _heuristic_intent(query),
        "intentSource": "heuristic",
        "didRewrite": False,
        "rewriteMs": int((time.perf_counter() - t0) * 1000),
        "usage": {"promptTokens": 0, "completionTokens": 0, "usageMissing": False},
    }
