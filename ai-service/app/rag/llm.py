from typing import Any, AsyncGenerator, Dict, List, Optional
from openai import AsyncOpenAI

from app.core.config import settings
from app.rag.retriever import LearnerContext


def build_system_prompt(learner: LearnerContext, chunks: List[Dict[str, Any]], intent: str = "CONCEPT_QA") -> str:
    purchased_str = (
        "、".join(learner.purchased_course_titles)
        if learner.purchased_course_titles
        else "暂无已购付费课（当前仅可访问免费试读内容与个人笔记）"
    )
    completed_str = "、".join(learner.completed_lesson_titles) if learner.completed_lesson_titles else "暂无已完成小节"
    current_str = (
        f"《{learner.current_course_title}》- {learner.current_lesson_title}（阅读进度 {learner.read_percent}%"
        + (f"，当前小节：{learner.active_heading}" if learner.active_heading else "")
        + "）"
        if learner.current_lesson_title
        else "未定位到具体阅读小节"
    )

    # Deduplicate overlapping Sentence Windows within the same lesson so we don't feed duplicate passages
    covered_windows: Dict[int, List[tuple[int, int]]] = {}
    context_blocks = []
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
    context_text = "\n\n---\n\n".join(context_blocks)

    return f"""你是「知源」在线图文专栏平台的专属 AI 助教。请严格遵守以下准则：
1. **严格基于检索资料作答**：只允许依据下方【检索到的讲义与个人笔记】回答，严禁编造讲义中未提及的课程内容。若资料不足以回答全部问题，请如实说明边界。
2. **标注引用编号**：在回答中引用观点或代码时，请在句末标注 `[1]`、`[2]`，方便学员一键跳转原文高亮。若命中【个人错题/私有笔记】，请温柔提醒学员这是他之前记录的易错点或笔记。
3. **结合实时学情因材施教**（当前识别意图：{intent}）：
   - 学员已购课程：{purchased_str}
   - 当前正在阅读：{current_str}
   - 已学完小节：{completed_str}
   - 解释时优先复用已学完的知识做类比，对尚未学到的概念先做通俗铺垫，不超纲堆砌术语。
4. **排版清晰**：善用小标题、要点列表和简短代码块，语气专业、温和、鼓励式。

【检索到的讲义与个人笔记】
{context_text}
"""


async def stream_deepseek_answer(
    learner: LearnerContext,
    chunks: List[Dict[str, Any]],
    query: str,
    history: Optional[List[Dict[str, str]]] = None,
    selected_text: Optional[str] = None,
    intent: str = "CONCEPT_QA",
) -> AsyncGenerator[Dict[str, Any], None]:
    user_content = query
    if selected_text and selected_text.strip():
        user_content = f"【我在讲义中划词选中的内容】\n{selected_text.strip()}\n\n【我的问题】\n{query}"

    system_prompt = build_system_prompt(learner, chunks, intent=intent)
    messages: List[Dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for turn in (history or [])[-6:]:
        if turn.get("role") in ("user", "assistant") and turn.get("content"):
            messages.append({"role": turn["role"], "content": turn["content"][:800]})
    messages.append({"role": "user", "content": user_content})

    client = AsyncOpenAI(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
    )
    stream = await client.chat.completions.create(
        model=settings.deepseek_model,
        messages=messages,
        temperature=0.3,
        stream=True,
        stream_options={"include_usage": True},
    )

    async for event in stream:
        if event.choices and event.choices[0].delta and event.choices[0].delta.content:
            yield {"type": "delta", "content": event.choices[0].delta.content}
        if getattr(event, "usage", None):
            yield {
                "type": "usage",
                "prompt_tokens": event.usage.prompt_tokens or 0,
                "completion_tokens": event.usage.completion_tokens or 0,
            }
