"""Reusable scrape orchestration used by the CLI and the daily pipeline."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from scraper.client import HttpClient
from scraper.discovery import DiscoveryResult, discover_facilities
from scraper.extraction import FacilityRecord, extract_facilities
from scraper.validation import ValidationReport, validate_scrape

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SCRAPES_DIR = ROOT / "data" / "scrapes"
DEFAULT_BASE_URL = "https://analyst-assessment-production.up.railway.app"


@dataclass
class ScrapeOutcome:
    run_id: str
    started_at: datetime
    finished_at: datetime
    base_url: str
    discovery: DiscoveryResult
    records: list[FacilityRecord]
    validation: ValidationReport
    snapshot: dict[str, Any]
    json_path: Optional[Path]

    @property
    def is_complete(self) -> bool:
        return not self.validation.incomplete

    @property
    def extraction_errors(self) -> list[str]:
        errors: list[str] = []
        errors.extend(self.discovery.errors)
        for record in self.records:
            for err in record.errors:
                errors.append(f"{record.name or record.source_url}: {err}")
        return errors


def run_scrape(
    base_url: Optional[str] = None,
    scrapes_dir: Optional[Path] = None,
    write_json: bool = True,
) -> ScrapeOutcome:
    resolved_base = (base_url or os.getenv("BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
    out_dir = scrapes_dir or DEFAULT_SCRAPES_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    started_at = datetime.now(timezone.utc)
    run_id = started_at.strftime("%Y%m%dT%H%M%SZ")

    logger.info("Starting scrape run %s against %s", run_id, resolved_base)
    client = HttpClient(base_url=resolved_base)

    discovery = discover_facilities(client)
    records = extract_facilities(client, discovery.facility_urls)
    validation = validate_scrape(discovery, records, scrapes_dir=out_dir)
    finished_at = datetime.now(timezone.utc)

    snapshot = {
        "metadata": {
            "run_id": run_id,
            "started_at": started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
            "base_url": resolved_base,
            "facility_count": len(records),
            "directory_count": len(discovery.directory_urls),
            "homepage_only_count": len(discovery.homepage_only_urls),
            "pages_visited": discovery.pages_visited,
            "reported_total_pages": discovery.reported_total_pages,
            "claimed_community_count": discovery.claimed_community_count,
            "extraction_status_counts": _status_counts(records),
        },
        "discovery": {
            "facility_urls": discovery.facility_urls,
            "directory_urls": discovery.directory_urls,
            "homepage_only_urls": discovery.homepage_only_urls,
            "errors": discovery.errors,
            "structural_warnings": discovery.structural_warnings,
        },
        "facilities": [record.to_dict() for record in records],
        "validation": validation.to_dict(),
    }

    json_path: Optional[Path] = None
    if write_json:
        json_path = out_dir / f"scrape_{run_id}.json"
        json_path.write_text(
            json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        logger.info("Wrote JSON snapshot to %s", json_path)

    return ScrapeOutcome(
        run_id=run_id,
        started_at=started_at,
        finished_at=finished_at,
        base_url=resolved_base,
        discovery=discovery,
        records=records,
        validation=validation,
        snapshot=snapshot,
        json_path=json_path,
    )


def _status_counts(records: list[FacilityRecord]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        counts[record.extraction_status] = counts.get(record.extraction_status, 0) + 1
    return counts
