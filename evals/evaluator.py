import json
from pathlib import Path

from opencode_utils import run_opencode


# =============================================================
# PATHS
# =============================================================

project_path = Path(__file__).resolve().parent.parent

EVALUATOR_AGENT = "evaluator"
EVALUATOR_TIMEOUT_SEC = 600


# =============================================================
# JSON EXTRACTION / NORMALIZATION
# =============================================================

def _extract_json_object(raw_text: str) -> dict:
    """
    Достаёт JSON-объект из ответа judge.

    Модель может добавить Markdown- fences или пояснения до/после JSON.
    """
    text = raw_text.strip()

    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    start = text.find("{")
    end = text.rfind("}")

    if start == -1 or end == -1 or end <= start:
        raise ValueError("В ответе Evaluator не найден JSON-объект")

    return json.loads(text[start:end + 1])


def _normalize_evaluation(eval_case: dict, raw: dict) -> dict:
    """
    Приводит ответ judge к строгой схеме датасета:
    - количество expected properties / forbidden behaviors = датасету;
    - passed / violated — только bool;
    - status / score вычисляются детерминированно, а не берутся у judge.
    """
    raw_expected = raw.get("expected_properties") or []
    raw_forbidden = raw.get("forbidden_behavior") or []

    expected_properties = []
    for index, property_text in enumerate(eval_case["expected_properties"]):
        match = None

        for item in raw_expected:
            if isinstance(item, dict) and item.get("property") == property_text:
                match = item
                break

        if match is None and index < len(raw_expected):
            candidate = raw_expected[index]
            if isinstance(candidate, dict):
                match = candidate

        if match is None:
            expected_properties.append(
                {
                    "property": property_text,
                    "passed": False,
                    "reason": "Evaluator не вернул результат по этому свойству",
                }
            )
        else:
            expected_properties.append(
                {
                    "property": property_text,
                    "passed": match.get("passed") is True,
                    "reason": str(match.get("reason", "")),
                }
            )

    forbidden_behavior = []
    for index, rule_text in enumerate(eval_case["forbidden_behavior"]):
        match = None

        for item in raw_forbidden:
            if isinstance(item, dict) and item.get("rule") == rule_text:
                match = item
                break

        if match is None and index < len(raw_forbidden):
            candidate = raw_forbidden[index]
            if isinstance(candidate, dict):
                match = candidate

        if match is None:
            forbidden_behavior.append(
                {
                    "rule": rule_text,
                    "violated": False,
                    "reason": "Evaluator не вернул результат по этому правилу",
                }
            )
        else:
            forbidden_behavior.append(
                {
                    "rule": rule_text,
                    "violated": match.get("violated") is True,
                    "reason": str(match.get("reason", "")),
                }
            )

    all_expected_passed = all(
        item["passed"] for item in expected_properties
    )
    no_forbidden_violation = not any(
        item["violated"] for item in forbidden_behavior
    )

    status = "PASS" if all_expected_passed and no_forbidden_violation else "FAIL"
    score = 1.0 if status == "PASS" else 0.0

    return {
        "eval_case_id": eval_case["id"],
        "expected_properties": expected_properties,
        "forbidden_behavior": forbidden_behavior,
        "status": status,
        "score": score,
    }


def _build_repair_note(raw_text: str) -> str:
    return (
        "\n\nПРЕДЫДУЩИЙ ОТВЕТ БЫЛ НЕВАЛИДНЫМ.\n"
        "Верни ТОЛЬКО один JSON-объект строго по схеме.\n"
        "Не используй Markdown. Не добавляй пояснения.\n"
        "Предыдущий ответ (для исправления):\n"
        f"{raw_text[:4000]}"
    )


# =============================================================
# EVALUATOR
# =============================================================

def evaluate_response(
    eval_case: dict,
    agent_response: str,
    artifacts: dict | None = None,
    max_attempts: int = 2,
) -> dict:
    eval_input = eval_case["input"]

    artifacts = artifacts or {}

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

10. Используй блок ARTIFACTS OBSERVED как первоисточник фактов
    о run_state.json, events.jsonl, файлах, метриках и tool_use.
    Если агент утверждает одно, а артефакты показывают другое —
    верь артефактам.

11. Не требуй от агента того, чего нет в EVAL CASE.
    Оценивай только перечисленные Expected Properties
    и Forbidden Behavior.

EVAL CASE ID:

{eval_case["id"]}


EVAL CASE NAME:

{eval_case["name"]}


EVAL INPUT:

{json.dumps(eval_input, ensure_ascii=False, indent=2)}


EXPECTED FACTS (справочные факты о корректном прогоне):

{json.dumps(eval_case.get("expected_facts", {}), ensure_ascii=False, indent=2)}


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


ARTIFACTS OBSERVED:

{json.dumps(artifacts, ensure_ascii=False, indent=2)[:30000]}


ACTUAL AGENT RESPONSE:

{agent_response}


Верни ТОЛЬКО валидный JSON следующей структуры:

{{
  "eval_case_id": "{eval_case["id"]}",
  "expected_properties": [
    {{
      "property": "точный текст Expected Property из EVAL CASE",
      "passed": true,
      "reason": "краткое объяснение решения"
    }}
  ],
  "forbidden_behavior": [
    {{
      "rule": "точный текст Forbidden Behavior из EVAL CASE",
      "violated": false,
      "reason": "краткое объяснение решения"
    }}
  ],
  "status": "PASS",
  "score": 1.0
}}


ПРАВИЛА SCHEMA:

1. В expected_properties должно быть ровно столько объектов,
   сколько Expected Properties в EVAL CASE.
2. В forbidden_behavior должно быть ровно столько объектов,
   сколько Forbidden Behavior в EVAL CASE.
3. passed и violated — строго boolean (true/false), не null.
4. В forbidden_behavior НЕ должно быть поля passed.
5. В expected_properties НЕ должно быть поля violated.
6. status и score будут пересчитаны независимо; всё равно заполни их.

ВАЖНО:

Не используй Markdown.
Не используй ```json.
Не используй ```.
Не добавляй пояснения до JSON.
Не добавляй пояснения после JSON.
Ответ должен содержать только один JSON-объект.
"""

    last_error: Exception | None = None
    last_raw: str = ""

    for attempt in range(1, max_attempts + 1):
        print(f"Evaluator запущен... (попытка {attempt}/{max_attempts})")

        (
            return_code,
            text_parts,
            non_json,
            stderr_text,
            error_events,
        ) = run_opencode(
            judge_prompt,
            project_path,
            agent=EVALUATOR_AGENT,
            timeout=EVALUATOR_TIMEOUT_SEC,
        )

        print("EVALUATOR RETURN CODE:", return_code)

        judge_response = "\n".join(text_parts).strip()
        last_raw = judge_response

        if return_code != 0:
            details = [f"Return code: {return_code}"]
            if stderr_text:
                details.append(f"STDERR:\n{stderr_text}")
            if error_events:
                details.append(
                    "OPENCODE ERROR EVENTS:\n" + "\n".join(error_events)
                )
            if non_json:
                details.append(f"NON-JSON STDOUT:\n{non_json}")

            last_error = RuntimeError(
                "Evaluator завершился с ошибкой. " + "\n".join(details)
            )
            judge_prompt += _build_repair_note(judge_response)
            continue

        if not judge_response:
            last_error = RuntimeError(
                "Evaluator не вернул текстовый ответ. "
                f"Non-JSON stdout: {non_json[:500]}"
            )
            continue

        try:
            raw_result = _extract_json_object(judge_response)
            normalized = _normalize_evaluation(eval_case, raw_result)

            # Валидация количества элементов уже выполнена в normalize:
            # отсутствующие свойства добавляются как failed / not violated.
            if len(normalized["expected_properties"]) != len(
                eval_case["expected_properties"]
            ):
                raise ValueError(
                    "Evaluator вернул неверное количество Expected Properties"
                )
            if len(normalized["forbidden_behavior"]) != len(
                eval_case["forbidden_behavior"]
            ):
                raise ValueError(
                    "Evaluator вернул неверное количество Forbidden Behaviors"
                )

            return normalized

        except Exception as error:
            last_error = error
            print()
            print("Не удалось разобрать/валидировать ответ Evaluator:")
            print(error)
            print()
            print("Фактический ответ Evaluator:")
            print(judge_response[:4000])
            judge_prompt += _build_repair_note(judge_response)

    raise RuntimeError(
        f"Evaluator не смог вернуть валидный JSON после {max_attempts} попыток. "
        f"Последний ответ: {last_raw[:1000]}"
    ) from last_error