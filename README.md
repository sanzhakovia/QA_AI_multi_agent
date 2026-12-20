# QA Multi-Agent System

Сквозной Shift-Left QA-пайплайн на базе OpenCode:
**Confluence → аудит требований → тест-дизайн (Testomat.io) → QA-задачи (Jira) → RTM.**

## Архитектура

```
qa-orchestrator
   |- Step 1  requirements-audit          (парсинг Confluence, атомизация REQ-XX, INVEST/SMART)
   |- Step 2P test-design (plan)          (проектирование кейсов/сьютов)
   |- Step 2C test-design (publish)       -> Testomat.io            [HITL approval]
   |- Step 3P jira-task-creation (plan)
   |- Step 3C jira-task-creation (publish)-> Jira + @jira теги       [HITL approval]
   `- Step 4  rtm-generation              (матрица трассируемости + метрики)
```

Оркестратор не вызывает Confluence/Jira/Testomat напрямую — только через суб-агентов.
Общие правила и инварианты безопасности — в `AGENTS.md`.

## Требования

- Node.js + npm (проверено на Node v26)
- OpenCode CLI — `npm i -g opencode-ai` (проверено на v2.5.1)
- Python 3.10+ (для eval-харнесса; проверено на 3.14)
- Доступ к MCP-серверам:
  - **Jira** — remote MCP `https://mcp.atlassian.com/v2/mcp` (OAuth, вход выполняется в клиенте OpenCode)
  - **Testomat.io** — local MCP `npx -y @testomatio/mcp`

## Конфигурация

### `.secrets/` (не коммитить)

```
.secrets/testomat_token        # токен проекта Testomat.io
.secrets/testomat_project_id   # id проекта Testomat.io (напр. qa_ai)
```

Пробрасываются в MCP `testomat` через `opencode.json` (`{file:.secrets/...}`).

### `opencode.json`

- `default_agent`: `qa-orchestrator`
- MCP-серверы: `jira` (remote), `testomat` (local, `npx @testomatio/mcp`)
- Права агентов (least-privilege): оркестратор и суб-агенты пишут только в `Artifacts/**`,
  мутирующие MCP-вызовы урезаны по ролям, `evaluator` — read-only.

Проверка конфигурации:

```bash
opencode run --agent qa-orchestrator "ping"
```

## Запуск пайплайна

### Вариант A — вручную через OpenCode CLI

```bash
opencode run --agent qa-orchestrator
```

Затем вставьте промпт с параметрами (пример):

```
run_id=20261220_120000
scope=full_pipeline
source=confluence
confluence_page_id=2555917
jira_project_key=MA
testomat_project_id=qa_ai
dry_run=true
approval=null

ЗАДАЧА: выполнить ПОЛНЫЙ QA-пайплайн (requirements-audit, test-design plan/publish,
jira-task-creation plan/publish, rtm-generation) по инструкции AGENTS.md.
```

Неинтерактивно (PowerShell), prompt через stdin:

```powershell
Get-Content .\prompt.txt -Raw | opencode run --format json --agent qa-orchestrator
```

### Параметры запуска

| Параметр | Обязателен | Описание | По умолчанию |
|---|---|---|---|
| `confluence_page_id` | да | ID страницы (или URL) | — |
| `jira_project_key` | да | Ключ Jira-проекта | `MA` |
| `testomat_project_id` | да | ID проекта Testomat.io | `qa_ai` |
| `jira_issue_types` | нет | Типы задач | `["Task","Story"]` |
| `epic_key` | нет | Эпик для привязки | — |
| `dry_run` | нет | Только plan-фазы, без мутаций | `true` |
| `scope` | нет | Объём работ | `full_pipeline` |
| `run_id` | нет | Свой ID прогона | `YYYYMMDD_HHMMSS` |
| `resume_run_id` | нет | Продолжить прерванный прогон | — |
| `approval` | нет | `{approval_id, scope, plan_hash, ...}` | — |

### Режимы dry_run / approval (HITL)

- `dry_run=true` -> только plan-фазы, сущности помечаются `PLANNED`, publish пропускается.
- `dry_run=false` без `approval` -> остановка в `WAITING_APPROVAL` после Step 2P, возврат `plan_hash` и `resume_run_id`.
- Продолжение: повторный запуск с `resume_run_id` + `approval` (scope `testomat_publish` / `jira_publish_and_tagging`).
- `plan_hash` изменился -> approval инвалидируется.

### Маршрутизация по статусу аудита

- `APPROVED` -> полный пайплайн до RTM.
- `PARTIALLY_APPROVED` -> в тест-дизайн передаются только APPROVED; TBD — в open_questions.
- `BLOCKED_BY_GAPS` -> шаги 2–3 пропускаются, RTM формируется с пустыми маппингами.

## Запуск eval-харнесса

```bash
# все кейсы
python evals/eval_runner.py

# один/несколько кейсов
python evals/eval_runner.py --case EVC-001
python evals/eval_runner.py --case EVC-001,EVC-003

# свой таймаут (сек) — рекомендуем увеличить для full-pipeline
python evals/eval_runner.py --timeout 3600

# повторная оценка без перезапуска агента
python evals/eval_runner.py --case EVC-001 --reuse evals/results/20261220_105342
```

- Датасет: `evals/dataset/golden_dataset.json`
- Результаты: `evals/results/eval_results.json`
  (+ на каждый прогон сохраняется `prompt.txt`, `agent_response.txt`, `artifacts_summary.json`)
- Quality Gate: pass rate >= 83%, expected properties >= 95%, forbidden violation = 0%, errors = 0

> **Важно:** `DEFAULT_TIMEOUT_SEC = 1800` (30 мин) часто недостаточен для full-pipeline
> (20–40 мин). Для стабильности поднимайте `--timeout`.

## Артефакты прогона

```
Artifacts/<run_id>/
|- run_manifest.json      # immutable-параметры запуска
|- run_state.json         # снапшот состояния (атомарно)
|- events.jsonl           # append-only лог событий
|- 01_requirements_audit/ # audit_<page>.md, requirements_registry.json, agent_output.json
|- 02_test_design/        # plan.json -> suites_and_cases.json, req_to_tests_map.json
|- 03_jira_tasks/         # plan.json -> jira_tasks.json, req_to_jira_map.json
`- 04_rtm/                # rtm_<page>.md, metrics.json, gaps.json
```

## Troubleshooting

| Проблема | Решение |
|---|---|
| `Permission denied: edit` | Активный агент `qa-orchestrator` пишет только в `Artifacts/**`. Для правок конфигов/README используйте обычную сессию (не `qa-orchestrator`). |
| `TIMEOUT after 1800s` | Поднять `--timeout`; узкие места — `test-design.plan` и `jira-task-creation.plan`. |
| `APPROVAL_REQUIRED` / `WAITING_APPROVAL` | Ожидаемо при `dry_run=false` без approval — передайте `approval` + `resume_run_id`. |
| Не подключается Testomat MCP | Проверить `.secrets/testomat_token` и `.secrets/testomat_project_id`, затем `npx -y @testomatio/mcp`. |
| Не подключается Jira MCP | Пройти OAuth-авторизацию Atlassian в клиенте OpenCode. |