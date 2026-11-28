# Implementation notes

Working notes and design considerations for the Bellhaven CRM reconciliation pipeline.

---

## Daily pipeline

`pipeline.py` (and `cron/daily_pipeline.cron` / `scripts/run_daily_pipeline.sh`) runs:

1. Scrape + persist facility snapshots (incomplete scrapes do not commit)
2. Match against the CRM and upsert proposals (fingerprints skip unchanged decided items)

No CRM writes in this job — approval and Apply stay in the review UI / executor.

---

## Review UI (primary)

Use the TypeScript review board (list + kanban), not Streamlit:

```bash
./scripts/run_review_ui.sh
# opens http://127.0.0.1:5173
# API: http://127.0.0.1:8000
```

- List view supports multi-select Approve / Reject / Apply
- Board view columns: Needs decision → Approved → Applied / Rejected / Needs attention
- Apply still goes through `executor.py` (fresh CRM check, CHOW SOP, no silent writes)

Legacy Streamlit UI remains available as `streamlit run review_app.py` but is not the default.

---

## Notice: expected parent is run-level, not facility-level

> **Notice:** Facilities scraped from Bellhaven’s website are treated as belonging to Bellhaven even when an individual facility page does not mention the parent company (e.g. Amberly Manor). The expected parent is therefore stored once on the `runs` table as `parent_name`, not repeated on every `facility_snapshots` row.

### Why

| Concern | Approach |
| --- | --- |
| Source of truth for ownership | Inferred from the operator website being scraped, not from per-page branding |
| Granularity | One expected parent per scrape batch → `runs.parent_name` |
| CRM comparison | Scraper establishes expected parent; CRM records the current parent; matching compares the two |

### Example of what we want to detect

| Field | Scraped / expected | CRM recorded |
| --- | --- | --- |
| Name | Bellhaven of Marietta | Bellhaven of Marietta |
| Address | 805 Colegate Drive | 805 Colegate Drive |
| Parent | Bellhaven (from `runs.parent_name`) | Cedar Trail |

Same facility identity, wrong parent in the CRM — that mismatch is intentional signal for reconciliation.

### Config

- Default: `Bellhaven Senior Living`
- Override: `EXPECTED_PARENT_NAME` in `.env`

### Caveats

- Assumes one operator website per pipeline run. Multi-operator batches would need a different model.
- `parent_name` is the *expected* operator label for matching. Resolving it to the CRM parent account id happens later in the matching stage.
- Older runs created before this column may have `parent_name = NULL`; new runs always set it.

---

## Care type mapping

Website offerings are mapped to CRM `care_type` values before create/CHOW payloads are built:

| Website | CRM |
| --- | --- |
| Assisted Living | Assisted Living |
| Memory Support | Memory Care |
| Short-Term Rehabilitation & Nursing | Skilled Nursing |

Unknown labels are left blank rather than written to the CRM.
