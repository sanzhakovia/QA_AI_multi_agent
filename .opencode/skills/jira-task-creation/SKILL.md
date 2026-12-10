---
name: jira-task-creation
description: Создание QA-задач в Jira со ссылками на тест-кейсы из Testomat.io
---

## Purpose
Автономный суб-агент `jira-task-creation` для создания **задач на тестирование** в Jira. Каждая QA-задача агрегирует один логически завершённый блок тестирования (фича, модуль, регрессионный набор) и содержит явный список тест-кейсов `TC-XXX` из Testomat.io. Также проставляет обратные теги `@jira:<KEY>` на тест-кейсы в Testomat.io.

## Inputs
1. `confluence_page_id` (string, обязательно).
2. `confluence_url` (string, обязательно).
3. `jira_project_key` (string, обязательно).
4. `testomat_project_id` (string, обязательно).
5. `approved_requirements` (list[object], обязательно) — `requirements_registry` со статусом `APPROVED`.
6. `req_to_tests_map` (dict, обязательно) — `{ "REQ-01": ["TC-101", "TC-102"] }` из Step 2.
7. `suites_and_cases` (object, обязательно) — для заголовков TC.
8. `jira_issue_types` (list[string], по умолчанию `["Task", "Story"]`).
9. `epic_key` (string, опционально).
10. `dry_run` (boolean, по умолчанию `true`).
11. `report_dir` (string, обязательно) — `./Artifacts/<run_id>/03_jira_tasks`.
12. `run_id` (string, обязательно).

## Procedure
1. **Дедупликация (Idempotency Check):**
   * `jira_search_issues('project = "<jira_project_key>" AND labels = "confluence-id-<page_id>"')`.
   * Сопоставь лейблы `req-<REQ-XX>` с `approved_requirements`. Покрытые → `EXISTING`.
2. **Группировка тест-кейсов в QA-задачи:**
   * Для каждого оставшегося `REQ-XX` определи группу `TC-XXX` из `req_to_tests_map`.
   * Объединяй в один QA-тикет только тест-кейсы одной фичи/модуля/сквозного сценария (по названию сьюта из `suites_and_cases`).
   * **Запрещено:**
     * один QA-тикет на всю страницу Confluence (God-Ticket);
     * отдельный QA-тикет на каждый атомарный `TC-XXX`.
3. **Шаблон `description` QA-задачи:**
   * **Контекст и цель тестирования:** модуль/фича.
   * **Источник требований:** `<confluence_url>`, идентификаторы `REQ-XX`.
   * **Тест-кейсы (Testomat.io):** таблица `TC-ID | Title | Type | Priority` со ссылками на `https://app.testomat.io/projects/<testomat_project_id>/tests/<tc_id>`.
   * **Acceptance Criteria QA-задачи (Gherkin):**
Given тест-кейсы TC-101, TC-102 созданы в Testomat.io
When QA-инженер выполняет их в рамках спринта
Then результаты зафиксированы в Testomat.io и статус задачи переведён в Done

text
4. **Labels:**
* `confluence-id-<page_id>`
* `req-<REQ-XX>` (для каждого связанного требования)
* `qa-task`
* `testomat-project-<testomat_project_id>`
5. **Тип задачи:** из `jira_issue_types` (приоритетно `Task`).
6. **Зависимости:** при логической блокировке между фичами — `jira_link_issues(Blocks / Relates)`.
7. **Синхронизация с Jira:**
* `dry_run == true`: `PLANNED-QA-1`, `PLANNED-QA-2`... Мутирующие вызовы запрещены.
* `dry_run == false`: `jira_create_issue` → сохранить `CORE-XXX`, затем `jira_link_issues`.
8. **Обратное тегирование Testomat.io (`dry_run == false`):**
* Для каждого созданного QA-тикета вызови `testomat_update_test(tc_id, add_tags=["@jira:<KEY>"])` для всех `TC-XXX` из его `test_case_ids`.
* При сбое — не откатывать создание тикета, зафиксировать `WARN_TESTOMAT_TAG_FAILED`.
9. **Сохранение артефактов:**
* `jira_tasks.json`
* `req_to_jira_map.json`
* `jira_tasks_summary.md`
* `agent_output.json`

## Rules
* **No God-Tasks:** одна задача = один логически завершённый блок за 1 спринт.
* **TC Must Exist:** каждый `TC-XXX` из `test_case_ids` присутствует в `req_to_tests_map`.
* **Strict Gherkin & Verifiable AC** — AC самой QA-задачи.
* **No Speculative Fields** — без Story Points, Assignee `Unassigned`.
* **Isolated FS** — только в `report_dir`.
* **Partial Failure Safety:** при сбое на N-й задаче — не удалять созданные, вернуть `PARTIAL_FAILURE` + `ERR_JIRA_PARTIAL_FAILURE`.

## Output
```json
{
"sync_status": "PLANNED | SYNCED | PARTIAL_FAILURE",
"jira_tasks": [
{ "key": "CORE-201 | PLANNED-QA-1",
 "status": "EXISTING | CREATED | PLANNED",
 "type": "Task",
 "summary": "QA: Regression — Login flow",
 "linked_reqs": ["REQ-01", "REQ-02"],
 "test_case_ids": ["TC-101", "TC-102", "TC-103"],
 "acceptance_criteria": "Given ... When ... Then ...",
 "links": [ { "type": "Blocks", "target": "CORE-202" } ] }
],
"req_to_jira_map": { "REQ-01": ["CORE-201"], "REQ-02": ["CORE-201"] },
"testomat_tagging": { "updated": ["TC-101", "TC-102"], "failed": [] },
"fs_warnings": []
}
Completion Criteria
- Проверены дубликаты Jira по confluence-id-<page_id>.
- 100% approved_requirements из req_to_tests_map привязаны к QA-задаче.
- У каждой QA-задачи непустой test_case_ids и валидные AC.
- Labels включают qa-task, req-*, testomat-project-*.
- При dry_run == false — тикеты созданы, зависимости связаны, @jira теги проставлены.
- Артефакты сохранены в report_dir.