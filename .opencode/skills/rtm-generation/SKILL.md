---
name: rtm-generation
description: Сборка матрицы трассируемости (требование → тесты → QA-задача Jira)
---

## Purpose
Автономный суб-агент `rtm-generation` для валидации связей между требованиями,
тест-кейсами и QA-задачами Jira, расчёта метрик покрытия и сохранения RTM в
изолированную директорию прогона. Всегда read-only.

## Inputs
1. `confluence_page_id` (string, обязательно).
2. `confluence_url` (string, обязательно).
3. `requirements_registry` (list[object], обязательно).
4. `req_to_tests_map` (dict, обязательно) — из Step 2 (может быть пустым при
   `BLOCKED_BY_GAPS`).
5. `req_to_jira_map` (dict, обязательно) — из Step 3 (может быть пустым).
6. `suites_and_cases` (object, опционально).
7. `jira_tasks` (list[object], опционально).
8. `testomat_project_id` (string, обязательно).
9. `jira_project_key` (string, обязательно).
10. `dry_run` (boolean, по умолчанию `true`).
11. `report_dir` (string, обязательно) — `./Artifacts/<run_id>/04_rtm`.
12. `run_id` (string, обязательно).
13. `phase` (string, обязательно) — всегда `"plan"`.
14. `checkpoint_id` (string, обязательно) — `"chk-04"`.
15. `doc_status` (string, опционально) — `APPROVED | PARTIALLY_APPROVED | BLOCKED_BY_GAPS`.
16. `security_findings` (list[object], опционально) — из Step 1.

## Procedure
1. **Валидация связей (Orphan Check):**
   * Для каждого `REQ-XX` проверь наличие в `req_to_tests_map` и `req_to_jira_map`.
   * Для каждого `TC-XXX` — существует ли `REQ-XX`.
   * Для каждого `CORE-XXX` — существует ли `REQ-XX`.
   * «Осиротевшие» → в `gaps_detected`.
2. **Классификация покрытия `REQ-XX`:**

   | Условие | `Coverage Status` |
   |---|---|
   | `status == BLOCKER` | `BLOCKED` |
   | `status == TBD` | `EXCLUDED_TBD` |
   | `status == DEPRECATED` | `DEPRECATED` |
   | Есть ≥1 TC и ≥1 Jira QA | `COVERED` |
   | Только TC **или** только Jira | `PARTIAL_GAP` |
   | Нет ни TC, ни Jira | `GAP` |

   В `dry_run=true` плановые идентификаторы `PLANNED-TC-*` и `PLANNED-QA-*`
   считаются валидными связями TC/Jira (это не GAP).

3. **Формирование RTM-таблицы (обязательный формат):**

   | REQ-ID | Title | Test Cases Count | Test Case IDs | Jira Task | Coverage Status |
   |---|---|---|---|---|---|
   | REQ-01 | Авторизация по email | 2 | TC-101, TC-102 | [CORE-201](https://<jira>/browse/CORE-201) | COVERED |
   | REQ-05 | Восстановление пароля | 0 | — | — | GAP |

   Правила:
   * `Test Cases Count` = `len(req_to_tests_map[req_id])`.
   * `Test Case IDs` — через запятую или `—`.
   * `Jira Task` — Markdown-ссылка на первый ключ; несколько — через запятую.
     `—`, если нет.
   * Порядок — по `REQ-ID` (числовой).

4. **Расчёт метрик:**
   * `total_requirements` — всего, кроме `DEPRECATED` и `EXCLUDED_TBD`.
   * `excluded_tbd_count` — число `EXCLUDED_TBD`.
   * `test_coverage_pct` = REQ с ≥1 TC / total × 100 (в dry-run учитываются
     `PLANNED-TC-*`).
   * `jira_coverage_pct` = REQ с ≥1 Jira / total × 100 (в dry-run учитываются
     `PLANNED-QA-*`).
   * `full_coverage_pct` = COVERED / total × 100.
   * `gap_count` = GAP + PARTIAL_GAP.
   * `doc_status` — эхо `doc_status` из входа в `metrics.json` (для контроля
     BLOCKED-режима).

   Security-находки **не** обнуляют покрытие: они идут в `gaps_detected` с
   `reason: "security_finding"` и в отдельный раздел RTM, но метрики считаются
   по требованиям.

5. **Сохранение артефактов:**
   * `rtm_<page_id>_preview.md` (при `dry_run == true`) или
     `rtm_<page_id>.md` (при `false`).
   * `metrics.json`, `gaps.json`, `agent_output.json`.

## Rules
* **Single Source of Truth:** цифры и связи только из входных маппингов.
* **Blocked Mode:** если `doc_status == BLOCKED_BY_GAPS` и маппинги пусты — RTM
  со всеми `REQ-XX` в статусе `BLOCKED` и пометкой `Pipeline halted at Step 1`;
  `full_coverage_pct = 0`, метрики всё равно рассчитаны.
* **Security Findings:** записать в `gaps_detected` (`reason: "security_finding"`),
  не менять статусы требований и не обнулять покрытие.
* **Isolated FS:** только в `report_dir`.
* **Fallback on FS Error:** `WARN_FS_WRITE_FAILED` + полный `rtm_markdown` в `Output`.

## Output
```json
{
  "rtm_file_path": "./Artifacts/<run_id>/04_rtm/rtm_<page_id>_preview.md",
  "doc_status": "APPROVED",
  "metrics": {
    "total_requirements": 12,
    "excluded_tbd_count": 0,
    "test_coverage_pct": 83.3,
    "jira_coverage_pct": 91.6,
    "full_coverage_pct": 83.3,
    "gap_count": 2,
    "doc_status": "APPROVED"
  },
  "gaps_detected": [
    { "req_id": "REQ-05", "reason": "no_test_cases" },
    { "req_id": "REQ-07", "reason": "no_jira_task" },
    { "orphan": "TC-999", "reason": "tc_without_req" }
  ],
  "rtm_markdown": "| REQ-ID | Title | Test Cases Count | Test Case IDs | Jira Task | Coverage Status |\n|---|---|---|---|---|---|\n| REQ-01 | ... | 2 | TC-101, TC-102 | [CORE-201](...) | COVERED |",
  "state_patch": {
    "steps": { "04_rtm": { "status": "DONE", "attempts": 1 } }
  },
  "errors": [],
  "fs_warnings": []
}
```

## Completion Criteria

- Все `REQ-XX`, `TC-XXX`, `CORE-XXX` проверены на «осиротевшие» связи.
- RTM-таблица содержит колонки `Test Cases Count`, `Test Case IDs`, `Jira Task`,
  `Coverage Status` для 100% `REQ-XX`.
- Метрики рассчитаны по формулам выше.
- Файл RTM сохранён с корректным суффиксом (`_preview` при `dry_run == true`).
- `metrics.json`, `gaps.json`, `agent_output.json` записаны в `report_dir`.
- `doc_status` и `security_findings` учтены; RTM-файл и `metrics.json` содержат
  `doc_status`.
