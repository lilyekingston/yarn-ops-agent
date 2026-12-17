# yarn-ops-agent 🧶

An AI on-call agent for data pipelines. When a pipeline fails or its data looks wrong, an LLM agent investigates with read-only tools, diagnoses the root cause, and responds only through a YAML-defined runbook enforced by deterministic guardrails.

The pipelines track the yarn world: yarn data from the **Ravelry API** and textile price indexes from the Federal Reserve's **FRED API**, loaded into Postgres.

> 🚧 In progress: see the roadmap below.

## How it works

1. **Pipelines** fetch, validate (Pydantic), and load data. Bad records are quarantined with a reason, and every run is logged.
2. **Quality checks** catch silent failures: row-count drops, schema drift, null rates, stale data, and data revisions. Each one becomes a structured event.
3. **The agent** (Claude, tool calling) investigates an event, submits a structured diagnosis, and proposes one runbook action.
4. **Guardrails** (plain Python, no AI) decide whether that action may run, needs human approval, or is blocked and escalated.
5. **Escalations** become GitHub Issues, de-duplicated by fingerprint. Every step is written to an audit log.

## Safety design

- Agent tools use **read-only** database connections, enforced by Postgres itself
- Actions are limited to an allowlist in `config/runbook.yaml` (e.g. retries are blocked for auth errors)
- High-risk or low-confidence actions require human approval
- Least-privilege credentials: the GitHub token can only manage issues in this repo

## Chaos testing

Seven injected failure scenarios (bad credentials, rate limiting, missing fields, a renamed field, dropped rows, stale data, data revisions). All seven are detected by the quality checks.

## Roadmap

- [x] Ingestion, validation, and run logging
- [x] Data quality checks and events
- [x] Chaos scenarios
- [x] LLM agent with guardrails and audit log
- [ ] GitHub Issues escalation
- [ ] CI with GitHub Actions
- [ ] Automated eval suite scoring the agent on every scenario
- [ ] Dashboard

## Run it locally

```bash
cp .env.example .env   # add your API keys
docker compose up -d
pip install -r requirements.txt
python -m src.pipeline.db
python -m src.pipeline.runner all
```