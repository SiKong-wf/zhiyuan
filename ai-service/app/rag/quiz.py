import json
import re
from typing import Any, Dict, List
from openai import AsyncOpenAI

from app.core.config import settings
from app.core.db import get_pg_conn
from app.rag.retriever import load_learner_context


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

    prompt = f"""你是「知源」课程的出题专家。请严格基于以下小节讲义，生成 3 道高质量随堂测验题（2 道单选题 + 1 道实战简答题），帮助学员检验掌握度。

课程：《{lesson['course_title']}》
小节：{lesson['title']}
讲义正文：
{lesson['markdown_content'][:3200]}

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

    client = AsyncOpenAI(
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        timeout=30.0,
    )
    resp = await client.chat.completions.create(
        model=settings.deepseek_model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.35,
    )
    raw = (resp.choices[0].message.content or "").strip()
    m = re.search(r"\[[\s\S]*\]", raw)
    if not m:
        raise RuntimeError("AI 出题返回格式异常，请重试")
    questions = json.loads(m.group(0))
    return {
        "courseId": course_id,
        "lessonId": lesson_id,
        "lessonTitle": lesson["title"],
        "questions": questions,
    }


async def grade_lesson_quiz(questions: List[Dict[str, Any]], user_answers: Dict[str, str]) -> Dict[str, Any]:
    results = []
    score = 0
    total = len(questions)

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
                client = AsyncOpenAI(
                    api_key=settings.deepseek_api_key,
                    base_url=settings.deepseek_base_url,
                    timeout=20.0,
                )
                r = await client.chat.completions.create(
                    model=settings.deepseek_model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.1,
                )
                raw = (r.choices[0].message.content or "").strip()
                m = re.search(r"\{[\s\S]*\}", raw)
                parsed = json.loads(m.group(0)) if m else {}
                is_correct = bool(parsed.get("correct", False))
                feedback = str(parsed.get("feedback") or q.get("explanation", ""))
            except Exception:
                is_correct = len(u_ans) >= 12
                feedback = q.get("explanation", "")
        if is_correct:
            score += 1
        results.append(
            {
                "id": q["id"],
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
    return {
        "score": score,
        "total": total,
        "accuracyPercent": round((score / total) * 100) if total else 0,
        "results": results,
    }
