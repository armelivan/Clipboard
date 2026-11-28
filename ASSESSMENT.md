# Clipboard Health — CRM Reconciliation Assessment

## Project status

- Status: Implementation complete; CRM review/apply and submission packaging in progress.
- Deadline: November 29, 2026, 1:48 PM EST.
- Expected effort: approximately 2 focused hours; record actual active working time honestly.
- Deliverable: a corrected CRM sandbox, supported by a reproducible reconciliation workflow.
- See `README.md` for how to run; `WRITEUP.md` for submission notes.

## 1. Business context

Clipboard Health works with long-term care (LTC) facilities. Roughly 60% of the facilities it works with are owned by larger corporate operators. Acquisitions, rebranding, divestitures and consolidation can make CRM account hierarchies stale, affecting sales outreach, corporate contract approval and billing.

Bellhaven Senior Living is a fictional corporate operator with multiple facilities. Its website provides evidence of its current facility portfolio. The CRM sandbox contains approximately 120 accounts, including stale, duplicate and mislabeled records.

The goal is to reconcile the current facility portfolio with CRM records while preserving historical financial relationships and requiring human approval for every CRM mutation.

## 2. Resources

- Website: https://analyst-assessment-production.up.railway.app
- API base: https://analyst-assessment-production.up.railway.app/api/v1
- API documentation: https://analyst-assessment-production.up.railway.app/api/docs
- CRM browser: use the personal read-only browser link provided in the assessment workspace.
- Authentication: `Authorization: Bearer <CRM_API_TOKEN>` on every API request.

Keep the personal token in an environment variable or a gitignored `.env` file. Do not commit it, the personalized browser URL, or credentials in logs, screenshots or demo recordings.

## 3. Functional requirements

1. **Scrape:** Extract every Bellhaven location, including name, street address, city, state, ZIP and care offerings. Retain source URLs as evidence.
2. **Match:** Retrieve the complete CRM dataset and reconcile facilities against all accounts, not only accounts already under Bellhaven. Classify matches, corrections, missing accounts, duplicates, ambiguous matches and existing Bellhaven accounts absent from the website.
3. **Review:** Provide a small local application that displays proposed changes, supporting evidence, rationale and approval/rejection controls.
4. **Apply:** Write approved changes through the CRM API only. No CRM mutations during scraping, matching or proposal generation.
5. **Repeat:** Include daily scheduling configuration (cron or GitHub Actions). Persist decisions and make reruns safe.
6. **Correct:** Actually run the pipeline, review proposals and apply justified changes to the sandbox before submission. Verify the resulting CRM state.

## 4. Business rules

| Finding | Proposed outcome |
| --- | --- |
| Confident match, correct data | No mutation required |
| Confident match, outdated name or other verified field | Update the applicable field(s) |
| Wrong parent | Direct re-parenting or CHOW, depending on financial history |
| No credible existing match | Create a facility account under Bellhaven |
| True duplicate | Mark the losing account `Inactive` and set `duplicate_of_account` to the surviving account ID |
| Bellhaven child absent from website | Review evidence; use `Needs Review` and an explanatory note when ownership or closure cannot be established |
| Ambiguous identity or conflicting evidence | Surface for manual review; do not guess |

Valid status values: `Active`, `Inactive`, `Needs Review`. The API has no merge or delete operation. Preserve useful existing notes and explain duplicate survivor choices in the submission writeup.

### Mandatory Change of Ownership (CHOW) SOP

When an existing facility account needs to move to a different parent:

```text
if lifetime_revenue > 0 AND outstanding_ar > 0:
    create a new facility account under the correct parent
    set OLD.chow_current_account = NEW.id
    preserve all other fields on the old account
else:
    update the existing account's parent_id directly
```

| Revenue history | Outstanding AR > 0 | Required outcome |
| --- | --- | --- |
| Yes | Yes | CHOW |
| Yes | No | Direct re-parenting |
| No | Yes | Direct re-parenting |
| No | No | Direct re-parenting |

- Do not transfer or overwrite historical revenue or receivables.
- Do not rename, deactivate or otherwise modify the protected old account as part of CHOW, except to set the required link.
- Check financial fields again before execution; if required information is missing or has materially changed, stop and require review.
- A historical account and its CHOW successor are intentionally distinct accounts, not ordinary duplicates.
- Handle partial failures without creating a second successor account on retry.

## 5. Proposed implementation

Keep the solution small and explainable. The following choices are provisional until the website and API have been inspected.

- Python + Requests / BeautifulSoup for ingestion and CRM integration.
- Deterministic normalization and matching; RapidFuzz only if useful.
- SQLite for proposals, decisions, evidence and execution state.
- Streamlit for the local review application.
- Cron for daily proposal generation.
- Focused tests for matching, CHOW and rerun behavior.

```text
Website + CRM API (read-only)
          |
          v
Normalize -> Match -> Classify / apply business rules
          |
          v
Persist proposals and evidence
          |
          v
Human review -> Reject / Approve
                            |
                            v
                   Validate -> Execute CRM API changes
                            |
                            v
                   Record result and verify
```

### Matching approach

- Normalize names, street addresses, city, state and ZIP while retaining original values for display.
- Use address and geographic agreement as strong evidence, with name similarity as complementary evidence.
- Consider rebranding, co-located facilities, care offerings and conflicting geographic evidence.
- Distinguish no credible match from multiple plausible matches before proposing creation.
- Detect existing duplicate and CHOW links before choosing a canonical account.
- Select duplicate survivors using financial history, existing relationships and record quality, not name similarity alone. Escalate financially sensitive or uncertain cases.
- Determine thresholds and tie-break rules after inspecting actual records; avoid hardcoding answers for particular sandbox accounts.

### Proposal and execution safety

- Show source URL, current CRM values, website values, match rationale and exact intended mutation(s).
- Store stable proposal fingerprints based on relevant evidence and intended changes, excluding volatile run timestamps.
- Persist approval, rejection and execution outcomes. Do not re-propose an unchanged decided item.
- Allow materially new evidence or a different proposed action to trigger a new review.
- Separate approval from execution success; surface failed or partially completed actions.
- Revalidate affected records before applying an approval; do not silently execute a materially different action.
- For multi-step CHOW, persist progress and reconcile against the CRM before retrying account creation. Inspect API capabilities for idempotency support.
- Validate scrape completeness and CRM pagination. Do not infer removals from a failed or partial scrape.
- Scheduled runs generate proposals only; human approval remains mandatory.

## 6. Execution plan

Timeboxes are targets, not a reporting convention. Adjust based on findings and report the actual time spent, including assessment-related planning, AI assistance, testing, reviewing and submission preparation.

- [ ] **Explore (15 min):** Inspect website structure, API schema, pagination, writable fields, Bellhaven parent identity and CRM anomalies. Confirm data access with read-only requests.
- [ ] **Ingest (15 min):** Implement scraper, CRM retrieval and normalization. Verify extraction completeness.
- [ ] **Match (30 min):** Implement entity resolution, classifications, duplicate handling and CHOW rules.
- [ ] **Review (25 min):** Build evidence display, persistent decisions and approval-gated execution.
- [ ] **Apply and demo (25 min):** Run pipeline, screen-record representative decisions, correct the CRM and verify changes in the browser.
- [ ] **Validate and submit (10 min):** Rerun, test key rules, include scheduler, finish documentation and submit.

Total target: 120 minutes. Prioritize a correct CRM and mandatory safeguards over UI polish.

## 7. Validation checklist

- [ ] All website locations and CRM pages retrieved.
- [ ] Correct Bellhaven parent identified.
- [ ] Confident, outdated, mis-parented, missing, duplicate and unlisted accounts handled where present.
- [ ] CHOW condition tested for all four revenue/AR combinations.
- [ ] CHOW historical accounts preserved and not flagged as duplicates.
- [ ] No CRM write without approval; rejection produces no write.
- [ ] Unchanged approved/rejected proposals do not reappear on rerun.
- [ ] Retry does not create duplicate accounts, including partial CHOW execution.
- [ ] Final CRM changes verified via API or browser.
- [ ] Daily scheduling configuration included.
- [ ] No personal credentials committed or visible in demo.

## 8. Demo and submission

Record approximately two minutes **during the actual review phase**, before all proposals have been decided. Show a few proposed changes with their evidence, approve one, reject one, and show the approved change landing in the CRM browser. Reject only a proposal you can reasonably justify; do not deliberately leave a known correction unapplied just to demonstrate rejection. If possible, demonstrate a CHOW proposal.

Submit:

- [ ] Public GitHub repository or shared ZIP/Drive link.
- [ ] Demo video link with anyone-with-the-link viewing permissions.
- [ ] Corrected CRM sandbox (changes actually applied).
- [ ] Honest estimate of actual active working time.
- [ ] Writeup: matching approach, duplicate survivor choices, how AI tools were used and verified, limitations, and what to build next.

Prepare for a 45-minute live walkthrough including a small live modification of the system. Be able to explain the implementation and tradeoffs.

## 9. Open questions before implementation

- How are all locations exposed on the website? Is pagination or JavaScript rendering involved?
- What are the exact CRM schemas, filters, writable fields and response formats?
- How is the Bellhaven corporate parent represented and identified?
- Which anomalies actually occur, and which matching signals discriminate them reliably?
- Does the API provide a way to make account creation idempotent or conditionally update records?
- How are care offerings represented in the CRM, if at all?

These are investigation items, not assumptions about the sandbox. Update the plan as evidence becomes available.
