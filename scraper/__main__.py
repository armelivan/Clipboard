"""CLI entry point for a one-off website scrape (JSON snapshot only)."""

from __future__ import annotations

import logging
import sys

from dotenv import load_dotenv

from scraper.runner import ROOT, run_scrape


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )


def _print_summary(snapshot: dict) -> None:
    meta = snapshot["metadata"]
    validation = snapshot["validation"]
    facilities = snapshot["facilities"]

    print("\n=== Scrape summary ===")
    print(f"Run ID:              {meta['run_id']}")
    print(f"Facilities:          {meta['facility_count']}")
    print(f"Directory:           {meta['directory_count']}")
    print(f"Homepage-only:       {meta['homepage_only_count']}")
    print(f"Pages visited:       {meta['pages_visited']}")
    print(f"Claimed on homepage: {meta['claimed_community_count']}")
    print(f"Extraction statuses: {meta['extraction_status_counts']}")
    print(f"Validation status:   {validation['status']}")
    print(f"Incomplete:          {validation['incomplete']}")

    missing = [
        (f.get("name") or f["source_url"], f["missing_fields"])
        for f in facilities
        if f.get("missing_fields")
    ]
    if missing:
        print("\nMissing fields:")
        for name, fields in missing:
            print(f"  - {name}: {', '.join(fields)}")
    else:
        print("\nMissing fields: none")

    anomalies = validation.get("anomalies") or []
    if anomalies:
        print("\nAnomalies:")
        for item in anomalies:
            print(f"  - {item}")
    else:
        print("\nAnomalies: none")

    failed = [f for f in facilities if f["extraction_status"] != "ok"]
    if failed:
        print("\nNon-OK extractions:")
        for facility in failed:
            print(
                f"  - {facility.get('name') or facility['source_url']}: "
                f"{facility['extraction_status']}"
            )


def main() -> int:
    _configure_logging()
    load_dotenv(ROOT / ".env")
    outcome = run_scrape()
    _print_summary(outcome.snapshot)
    return 0 if outcome.is_complete else 1


if __name__ == "__main__":
    sys.exit(main())
