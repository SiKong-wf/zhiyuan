import json
import logging
import re
import time
from typing import Any, Dict, List
from openai import AsyncOpenAI

from app.core.config import settings

logger = logging.getLogger(__name__)

ANAPHORA_HINTS = ("这里", "这个", "这种", "那个", "第二种", "第一种", "它", "上面", "前面", "刚才", "怎么实现", "举个例子", "再讲", "为什么会这样")


def _heuristic_intent(query: str) -> str:
    if any(k in query for k in ("总结", "复习", "回顾", "第 1", "第1", "前几章", "对比")):
        return "CHAPTER_REVIEW"
    if any(k in query for k in ("代码", "示例", "怎么写", "报错", "语法")):
        return "CODE_EXPLAIN"
    return "CONCEPT_QA"


async def rewrite_query_and_route(
    query: str,
    history: List[Dict[str, str]],
    current_lesson_title: str = "",
    selected_text: str = "",
) -> Dict[str, Any]:
    """
    Multi-turn Query Rewriting + Intent Routing.
    Skips LLM rewrite (0ms overhead) when single-turn & already self-contained.
    """
    t0 = time.perf_counter()
    needs_rewrite = bool(history) or (
        bool(current_lesson_title) and any(h in query for h in ANAPHORA_HINTS)
    )

    if not needs_rewrite or not settings.deepseek_api_key:
        return {
            "rewrittenQuery": query,
            "intent": _heuristic_intent(query),
            "didRewrite": False,
            "rewriteMs": 0,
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

只输出严格 JSON，不要解释：
{{"rewritten_query": "改写后的独立检索词", "intent": "CONCEPT_QA|CHAPTER_REVIEW|CODE_EXPLAIN|OUT_OF_SCOPE"}}"""

    try:
        client = AsyncOpenAI(
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            timeout=8.0,
        )
        resp = await client.chat.completions.create(
            model=settings.deepseek_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            max_tokens=160,
        )
        raw = (resp.choices[0].message.content or "").strip()
        m = re.search(r"\{[\s\S]*\}", raw)
        if m:
            parsed = json.loads(m.group(0))
            rewritten = str(parsed.get("rewritten_query") or query).strip()
            intent = str(parsed.get("intent") or _heuristic_intent(query)).strip()
            return {
                "rewrittenQuery": rewritten,
                "intent": intent,
                "didRewrite": rewritten != query,
                "rewriteMs": int((time.perf_counter() - t0) * 1000),
            }
    except Exception as exc:
        logger.warning("Query rewrite failed, falling back to original query: %s", exc)

    return {
        "rewrittenQuery": query,
        "intent": _heuristic_intent(query),
        "didRewrite": False,
        "rewriteMs": int((time.perf_counter() - t0) * 1000),
    }
