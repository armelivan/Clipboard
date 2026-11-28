# Bellhaven CRM Reconciliation — Submission Notes

## Summary

I scraped Bellhaven’s website (35 facilities), matched them against all CRM accounts, and generated proposed changes. I reviewed each one in a local review board and applied the justified ones through the CRM API.

Approving a change in the board only records the decision. The CRM is written only when **Apply** is clicked, and Apply re-checks the live record first.

## How it works

1. **Scrape:** handles pagination, removes duplicate URLs, keeps the source URL for every facility, and refuses to save an incomplete scrape.
2. **Match:** compares each website facility against every CRM account, not just Bellhaven’s. Address (street + ZIP) is the main evidence; name and phone support it.
3. **Propose:** turns matches into actions: update details, fix parent, change of ownership (CHOW), mark duplicate, add missing facility, needs investigation. No CRM writes at this stage.
4. **Review:** list and board views showing website vs CRM side by side, with approve/reject and bulk actions.
5. **Apply:** re-reads the live account, stops if it has changed, then writes.
6. **Repeat:** a daily cron job runs scrape, match and propose only. Items already decided are not proposed again unless the evidence changes.

## Matching approach

- Addresses are normalized (Ave/Avenue, W/West, Pike/Pk) before comparing.
- PO Box billing addresses are recognized and replaced with the physical street from the website.
- A ZIP is corrected only when the street already matches.
- If no account matches, a new facility is created under Bellhaven.
- Fields the system updates: name, parent, address, phone. Website care labels are mapped to CRM care types when known (`Assisted Living`, `Memory Care`, `Skilled Nursing`); unknown labels are left blank rather than written raw. Administrator stays evidence-only.

## Change of ownership (CHOW)

Rule: if lifetime revenue > 0 AND outstanding AR > 0, create a new account under Bellhaven and link the old one to it. Otherwise, change the parent directly.

- All four revenue/AR combinations are covered by unit tests.
- If the money changes between approval and apply, the apply is blocked.
- Historical CHOW accounts are preserved and not treated as ordinary duplicates.

## Duplicate survivor choices

Losing records are set to Inactive and point to the survivor (`duplicate_of_account`). Survivors are chosen using financial history, existing Bellhaven relationships, and record quality (including phone agreement with the website), not name similarity alone. Tied or financially sensitive cases are escalated or called out in review.

## Judgment calls

- **Amberly Manor:** listed on Bellhaven’s site without Bellhaven branding. Treated as a new Bellhaven facility when no credible same-site CRM match existed.
- **Near-miss identities:** facilities with similar names in the same city/ZIP but different streets/phones/operators were treated as separate and created (or left for review) rather than force-matched.
- **CRM Bellhaven children absent from the website:** closure or sale cannot be confirmed from the site alone, so they were set to Needs Review with an explanatory note rather than deactivated.

## Safety checks

- Nothing writes to the CRM without approval; rejecting writes nothing.
- Apply re-checks the live account and stops if anything relevant changed.
- If a CHOW fails halfway, retrying reuses the account already created instead of making a second one.
- Approval and execution are tracked separately; failed or partial applies show as “Needs attention”.
- An incomplete scrape is never used to infer that facilities were removed.
- The API token lives in a gitignored `.env` file.

## How I used AI tools

I built this with an AI coding assistant (Cursor). It wrote most of the code; I directed the design, reviewed every proposal, and made the final call on each CRM change. I verified its work by:

- running the unit tests (executor safety, CHOW rules, care-type mapping, rerun behavior, pipeline stages);
- checking proposals against live CRM data with read-only API calls before applying;
- confirming applied changes in the CRM browser;
- checking advice with a second model where judgment was unclear.

## Limitations

- Care-type mapping covers the website labels seen in this sandbox; unfamiliar labels stay blank.
- Some duplicate ties still depend on stable sort order when financial and identity evidence are equal.
- The review board cannot undo a rejection without a new proposal fingerprint.
- Cron still needs one absolute path to the portable shell wrapper on the host.

## What I’d build next

- Field-level approval (include/exclude individual fields).
- Stronger tie-breaks for duplicates, with a required human pick when evidence is tied.
- Ability to reopen decisions in the board.
- Deploy the daily job (e.g. GitHub Actions) with alerts.

## Time spent

About **[fill in]** hours of active work, including planning, AI-assisted development, testing, reviewing proposals, applying changes, the demo, and this writeup.
