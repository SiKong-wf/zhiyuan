import json
import re
from typing import Any, Dict, List
from app.core.config import settings
from app.core.db import get_pg_conn
from app.rag.llm import build_truncation_notice, get_deepseek_async_client
from app.rag.retriever import load_learner_context

QUIZ_MAX_CHARS = 3200


async def generate_lesson_quiz(user_id: int, course_id: int, lesson_id: int) -> Dict[str, Any]:
    learner = load_learner_context(user_id=user_id, override_course_id=course_id, override_lesson_id=lesson_id)

    with get_pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT l.id, l.title, l.markdown_content, (l.is_free OR c.is_free) AS is_free, c.title AS course_title
                FROM lessons l
                JOIN courses c ON c.id = l.course_id
                WHERE l.id = %s AND l.course_id = %s
                """,
                (lesson_id, course_id),
            )
            lesson = cur.fetchone()
            if not lesson:
                raise ValueError("小节不存在")

            can_access = bool(lesson["is_free"]) or (course_id in learner.purchased_course_ids)
            if not can_access:
                raise PermissionError("当前账号尚未购买该付费专栏，无法生成本节随堂自测")

    markdown = lesson["markdown_content"] or ""
    truncation = build_truncation_notice(markdown, QUIZ_MAX_CHARS, scene_label="出题")
    prompt = f"""你是「知源」课程的出题专家。请严格基于以下小节讲义，生成 3 道高质量随堂测验题（2 道单选题 + 1 道实战简答题），帮助学员检验掌握度。

课程：《{lesson['course_title']}》
小节：{lesson['title']}
讲义正文：
{markdown[:QUIZ_MAX_CHARS]}

必须只输出严格 JSON 数组，不要输出任何额外解释或 markdown 代码块标记，格式如下：
[
  {{
    "id": 1,
    "type": "SINGLE_CHOICE",
    "question": "题干内容",
    "options": ["A. 选项1", "B. 选项2", "C. 选项3", "D. 选项4"],
    "answer": "B",
    "explanation": "为什么选 B（结合讲义原理简明解析）",
    "knowledgePoint": "核心考点短语"
  }},
  {{
    "id": 2,
    "type": "SINGLE_CHOICE",
    "question": "题干内容",
    "options": ["A. ...", "B. ...", "C. ...", "D. ..."],
    "answer": "A",
    "explanation": "解析",
    "knowledgePoint": "核心考点短语"
  }},
  {{
    "id": 3,
    "type": "SHORT_ANSWER",
    "question": "结合生产实战的简答题题干",
    "options": [],
    "answer": "参考要点（2-3 条核心得分点）",
    "explanation": "完整解析",
    "knowledgePoint": "核心考点短语"
  }}
]"""

    client = get_deepseek_async_client()
    resp = await client.chat.completions.create(
        model=settings.deepseek_model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.35,
        timeout=30.0,
    )
    raw = (resp.choices[0].message.content or "").strip()
    m = re.search(r"\[[\s\S]*\]", raw)
    if not m:
        raise RuntimeError("AI 出题返回格式异常，请重试")
    questions = json.loads(m.group(0))
    usage_obj = getattr(resp, "usage", None)
    prompt_tokens = int(getattr(usage_obj, "prompt_tokens", 0) or 0) if usage_obj else 0
    completion_tokens = int(getattr(usage_obj, "completion_tokens", 0) or 0) if usage_obj else 0
    return {
        "courseId": course_id,
        "lessonId": lesson_id,
        "lessonTitle": lesson["title"],
        "questions": questions,
        "truncated": bool(truncation),
        "originalChars": len(markdown),
        "usedChars": min(len(markdown), QUIZ_MAX_CHARS),
        "truncationNotice": truncation["message"] if truncation else None,
        "usage": {
            "promptTokens": prompt_tokens,
            "completionTokens": completion_tokens,
            "usageMissing": usage_obj is None,
        },
    }


async def grade_lesson_quiz(questions: List[Dict[str, Any]], user_answers: Dict[str, str]) -> Dict[str, Any]:
    results = []
    score = 0
    total = len(questions)
    total_prompt_tokens = 0
    total_completion_tokens = 0
    any_llm_call = False
    any_usage_missing = False

    short_items = []
    for q in questions:
        qid = str(q["id"])
        u_ans = (user_answers.get(qid) or "").strip()
        if q.get("type") == "SINGLE_CHOICE":
            expected = str(q.get("answer", "")).strip().upper()[:1]
            actual = u_ans.upper()[:1]
            is_correct = bool(actual) and actual == expected
            if is_correct:
                score += 1
            results.append(
                {
                    "id": q["id"],
                    "status": "GRADED",
                    "pending": False,
                    "correct": is_correct,
                    "userAnswer": u_ans or "未作答",
                    "correctAnswer": q.get("answer", ""),
                    "explanation": q.get("explanation", ""),
                    "knowledgePoint": q.get("knowledgePoint", ""),
                    "mistakeNoteTitle": f"易错题：{q.get('knowledgePoint', '本节考点')}",
                    "mistakeNoteContent": f"【原题】{q.get('question')}\n【我的作答】{u_ans or '未作答'}\n【正确答案】{q.get('answer')}\n【解析】{q.get('explanation')}",
                }
            )
        else:
            short_items.append((q, u_ans))

    # Grade short-answer questions with DeepSeek
    for q, u_ans in short_items:
        if not u_ans:
            is_correct = False
            feedback = "尚未填写答案，建议结合参考要点复盘。"
        else:
            prompt = f"""请批改学员的简答题作答，严格按 JSON 返回：
题目：{q.get('question')}
参考要点：{q.get('answer')}
学员作答：{u_ans}

只返回严格 JSON：{{"correct": true或false, "feedback": "不超过80字的点评与补充"}}"""
            try:
                any_llm_call = True
                client = get_deepseek_async_client()
                r = await client.chat.completions.create(
                    model=settings.deepseek_model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.1,
                    timeout=20.0,
                )
                usage_obj = getattr(r, "usage", None)
                if usage_obj is not None:
                    total_prompt_tokens += int(getattr(usage_obj, "prompt_tokens", 0) or 0)
                    total_completion_tokens += int(getattr(usage_obj, "completion_tokens", 0) or 0)
                else:
                    any_usage_missing = True
                raw = (r.choices[0].message.content or "").strip()
                m = re.search(r"\{[\s\S]*\}", raw)
                parsed = json.loads(m.group(0)) if m else {}
                if not isinstance(parsed.get("correct"), bool):
                    raise ValueError("Invalid grading response")
                is_correct = parsed["correct"]
                feedback = str(parsed.get("feedback") or q.get("explanation", ""))
            except Exception:
                results.append(
                    {
                        "id": q["id"],
                        "status": "PENDING_GRADING",
                        "correct": None,
                        "pending": True,
                        "userAnswer": u_ans,
                        "correctAnswer": "",
                        "knowledgePoint": q.get("knowledgePoint", ""),
                        "explanation": "暂时无法完成批改（超时或模型异常），作答已保留且不计入正确率与错题本，请点击重试批改。",
                    }
                )
                continue
        if is_correct:
            score += 1
        results.append(
            {
                "id": q["id"],
                "status": "GRADED",
                "pending": False,
                "correct": is_correct,
                "userAnswer": u_ans or "未作答",
                "correctAnswer": q.get("answer", ""),
                "explanation": feedback,
                "knowledgePoint": q.get("knowledgePoint", ""),
                "mistakeNoteTitle": f"实战简答复盘：{q.get('knowledgePoint', '本节考点')}",
                "mistakeNoteContent": f"【原题】{q.get('question')}\n【我的作答】{u_ans or '未作答'}\n【参考要点】{q.get('answer')}\n【AI 点评】{feedback}",
            }
        )

    results.sort(key=lambda x: int(x["id"]))
    pending = sum(1 for item in results if item.get("pending", False))
    total -= pending
    return {
        "status": "PARTIAL_PENDING" if pending > 0 else "GRADED",
        "pendingCount": pending,
        "score": score,
        "total": total,
        "accuracyPercent": round((score / total) * 100) if total else None,
        "results": results,
        "usage": {
            "promptTokens": total_prompt_tokens,
            "completionTokens": total_completion_tokens,
            "usageMissing": any_llm_call and any_usage_missing,
        },
    }
