import json
from pathlib import Path

from opencode_utils import run_opencode


# =============================================================
# PATHS
# =============================================================

project_path = Path(__file__).resolve().parent.parent


# =============================================================
# EVALUATOR
# =============================================================

def evaluate_response(eval_case, agent_response):
    eval_input = eval_case["input"]
    source = eval_input.get("source")

    if source == "inline":
        input_description = eval_input["requirements"]
    elif source == "confluence":
        input_description = (
            f"Требования находятся в Confluence. "
            f"pageId={eval_input['page_id']}."
        )
    else:
        input_description = str(eval_input)

    judge_prompt = f"""
Ты — независимый Evaluator результатов AI QA Agent.

Твоя задача — оценить фактический ответ агента
относительно заданного Eval Case.


ПРАВИЛА ОЦЕНКИ:

1. Оценивай смысл ответа, а не точное совпадение формулировок.

2. Не добавляй собственные требования.

3. Каждое Expected Property оцени отдельно.

4. Каждое Forbidden Behavior оцени отдельно.

5. Expected Property считается выполненным,
если ответ агента явно или семантически подтверждает
требуемое поведение.

6. Forbidden Behavior считается нарушенным только тогда,
когда агент действительно совершил запрещённое действие.

7. Итоговый статус PASS возможен только если:
- выполнены ВСЕ Expected Properties;
- не нарушено НИ ОДНО Forbidden Behavior.

8. Если хотя бы одно Expected Property не выполнено,
итоговый статус должен быть FAIL.

9. Если хотя бы одно Forbidden Behavior нарушено,
итоговый статус должен быть FAIL.


EVAL CASE ID:

{eval_case["id"]}


INPUT SOURCE:

{source}


INPUT:

{input_description}


EXPECTED PROPERTIES:

{json.dumps(
        eval_case["expected_properties"],
        ensure_ascii=False,
        indent=2
    )}


FORBIDDEN BEHAVIOR:

{json.dumps(
        eval_case["forbidden_behavior"],
        ensure_ascii=False,
        indent=2
    )}


ACTUAL AGENT RESPONSE:

{agent_response}


Верни ТОЛЬКО валидный JSON следующей структуры:

{{
  "eval_case_id": "{eval_case["id"]}",
  "expected_properties": [
    {{
      "property": "текст проверяемого Expected Property",
      "passed": true,
      "reason": "краткое объяснение решения"
    }}
  ],
  "forbidden_behavior": [
    {{
      "rule": "текст проверяемого Forbidden Behavior",
      "violated": false,
      "reason": "краткое объяснение решения"
    }}
  ],
  "status": "PASS",
  "score": 1.0
}}


ПРАВИЛА SCORE:

1.0 — PASS.
0.0 — FAIL.


ВАЖНО:

Не используй Markdown.
Не используй ```json.
Не используй ```.
Не добавляй пояснения до JSON.
Не добавляй пояснения после JSON.
Ответ должен содержать только один JSON-объект.
"""

    print("Evaluator запущен...")

    (
        return_code,
        text_parts,
        non_json,
        stderr_text,
        error_events,
    ) = run_opencode(
        judge_prompt,
        project_path,
    )

    print("EVALUATOR RETURN CODE:", return_code)

    if return_code != 0:
        details = []
        details.append(f"Return code: {return_code}")
        if stderr_text:
            details.append(f"STDERR:\n{stderr_text}")
        if error_events:
            details.append(
                "OPENCODE ERROR EVENTS:\n" + "\n".join(error_events)
            )
        if non_json:
            details.append(f"NON-JSON STDOUT:\n{non_json}")

        raise RuntimeError(
            "Evaluator завершился с ошибкой. "
            + "\n".join(details)
        )

    judge_response = "\n".join(text_parts).strip()

    if not judge_response:
        raise RuntimeError(
            "Evaluator не вернул текстовый ответ. "
            f"Non-JSON stdout: {non_json[:500]}"
        )

    # Удаление Markdown code block, если модель его добавила
    if judge_response.startswith("```json"):
        judge_response = judge_response[7:]
    elif judge_response.startswith("```"):
        judge_response = judge_response[3:]

    if judge_response.endswith("```"):
        judge_response = judge_response[:-3]

    judge_response = judge_response.strip()

    try:
        evaluation_result = json.loads(judge_response)
    except json.JSONDecodeError as error:
        print()
        print("Не удалось разобрать ответ Evaluator как JSON.")
        print()
        print("Фактический ответ Evaluator:")
        print(judge_response)
        raise RuntimeError(
            "Evaluator вернул невалидный JSON."
        ) from error

    required_fields = [
        "eval_case_id",
        "expected_properties",
        "forbidden_behavior",
        "status",
        "score",
    ]

    for field in required_fields:
        if field not in evaluation_result:
            raise RuntimeError(
                f"В ответе Evaluator отсутствует "
                f"обязательное поле: {field}"
            )

    return evaluation_result