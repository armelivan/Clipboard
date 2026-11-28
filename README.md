# Bellhaven CRM Reconciliation

Scrapes Bellhaven Senior Living’s facility website, matches locations against a CRM sandbox, and proposes corrections for human review. CRM writes happen only after explicit approval and Apply.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Fill CRM_API_TOKEN (and optional CRM_BROWSER_URL) in .env

cd web && npm install && cd ..
```

Never commit `.env`. The token and personal CRM browser URL stay local.

## Daily pipeline (proposals only)

```bash
./scripts/run_daily_pipeline.sh
# or: python pipeline.py
```

Stages: scrape → persist snapshot → match → upsert proposals. No CRM mutations.

Cron example (replace with your absolute checkout path, or install from the repo root):

```bash
echo "0 6 * * * $(pwd)/scripts/run_daily_pipeline.sh" | crontab -
```

See `cron/daily_pipeline.cron`.

## Review UI

```bash
./scripts/run_review_ui.sh
# Board: http://127.0.0.1:5173
# API:   http://127.0.0.1:8000/docs
```

Approve / Reject records a decision. **Apply** re-reads the live CRM account, validates CHOW rules, then writes. Legacy Streamlit UI: `./scripts/run_review_app.sh`.

## Tests

```bash
source .venv/bin/activate
python -m unittest discover -s tests -q
```

## Layout

| Path | Role |
| --- | --- |
| `scraper/` | Website discovery, extraction, validation |
| `crm_client.py` | Read/write CRM API client |
| `matcher.py` | Entity matching (read-only) |
| `reconciliation.py` | Business rules → proposals |
| `executor.py` | Apply approved proposals safely |
| `pipeline.py` | Daily scrape + match entry point |
| `review_api.py` + `web/` | Review board |
| `db/` | SQLite schema and store |
| `WRITEUP.md` | Submission notes (approach, judgments, AI use) |

## Safety

- Incomplete scrapes are not committed and do not imply removals
- Unchanged decided proposals are not re-opened on rerun
- Apply stops if the live account changed materially
- Partial CHOW progress is persisted so retries do not create a second successor
