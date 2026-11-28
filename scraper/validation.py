"""Validate scrape completeness and distinguish incomplete runs from real reductions."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from scraper.discovery import DiscoveryResult
from scraper.extraction import FacilityRecord

logger = logging.getLogger(__name__)


@dataclass
class ValidationReport:
    status: str
    checks: list[dict[str, Any]] = field(default_factory=list)
    anomalies: list[str] = field(default_factory=list)
    incomplete: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "incomplete": self.incomplete,
            "checks": self.checks,
            "anomalies": self.anomalies,
        }


def _add_check(
    checks: list[dict[str, Any]],
    name: str,
    passed: bool,
    detail: str,
    severity: str = "error",
) -> None:
    checks.append(
        {
            "name": name,
            "passed": passed,
            "severity": severity if not passed else "info",
            "detail": detail,
        }
    )


def _load_previous_snapshot(scrapes_dir: Path) -> Optional[dict[str, Any]]:
    if not scrapes_dir.exists():
        return None
    snapshots = sorted(scrapes_dir.glob("scrape_*.json"))
    if not snapshots:
        return None
    try:
        return json.loads(snapshots[-1].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Could not read previous snapshot %s: %s", snapshots[-1], exc)
        return None


def validate_scrape(
    discovery: DiscoveryResult,
    records: list[FacilityRecord],
    scrapes_dir: Optional[Path] = None,
) -> ValidationReport:
    checks: list[dict[str, Any]] = []
    anomalies: list[str] = []
    incomplete = False

    if discovery.errors:
        incomplete = True
        for err in discovery.errors:
            _add_check(checks, "discovery_error", False, err)

    for warning in discovery.structural_warnings:
        _add_check(checks, "structural_warning", False, warning, severity="warning")

    unique_urls = len(discovery.facility_urls)
    directory_count = len(discovery.directory_urls)
    homepage_only_count = len(discovery.homepage_only_urls)

    _add_check(
        checks,
        "urls_discovered",
        unique_urls > 0,
        f"Discovered {unique_urls} unique facility URLs "
        f"({directory_count} directory, {homepage_only_count} homepage-only)",
    )
    if unique_urls == 0:
        incomplete = True

    if discovery.reported_total_pages is not None:
        pages_ok = discovery.pages_visited >= discovery.reported_total_pages
        _add_check(
            checks,
            "pagination_complete",
            pages_ok,
            f"Visited {discovery.pages_visited} of "
            f"{discovery.reported_total_pages} reported directory pages",
        )
        if not pages_ok:
            incomplete = True

    if discovery.claimed_community_count is not None:
        matches_claim = unique_urls == discovery.claimed_community_count
        _add_check(
            checks,
            "matches_homepage_claim",
            matches_claim,
            f"Homepage claims {discovery.claimed_community_count} communities; "
            f"discovered {unique_urls}",
            severity="warning",
        )
        if not matches_claim and not incomplete:
            anomalies.append(
                "Discovered facility count differs from homepage claimed community count"
            )

    fetch_failures = [r for r in records if r.extraction_status == "fetch_failed"]
    structure_errors = [r for r in records if r.extraction_status == "structure_error"]
    partials = [r for r in records if r.extraction_status == "partial"]
    oks = [r for r in records if r.extraction_status == "ok"]

    _add_check(
        checks,
        "extraction_coverage",
        len(fetch_failures) == 0 and len(structure_errors) == 0,
        f"{len(oks)} ok, {len(partials)} partial, "
        f"{len(structure_errors)} structure_error, {len(fetch_failures)} fetch_failed",
    )
    if fetch_failures or structure_errors:
        incomplete = True

    for record in records:
        for anomaly in record.anomalies:
            anomalies.append(f"{record.name or record.source_url}: {anomaly}")
        if record.missing_fields:
            anomalies.append(
                f"{record.name or record.source_url}: missing {', '.join(record.missing_fields)}"
            )

    for url in discovery.homepage_only_urls:
        matching = next((r for r in records if r.source_url == url), None)
        label = matching.name if matching and matching.name else url
        anomalies.append(f"Facility listed on homepage but not in directory: {label}")

    # Compare against prior successful snapshot when available.
    if scrapes_dir is not None:
        previous = _load_previous_snapshot(scrapes_dir)
        if previous:
            prev_meta = previous.get("metadata", {})
            prev_count = prev_meta.get("facility_count")
            prev_incomplete = bool(previous.get("validation", {}).get("incomplete"))
            if isinstance(prev_count, int):
                if unique_urls < prev_count:
                    if incomplete or prev_incomplete:
                        _add_check(
                            checks,
                            "count_vs_previous",
                            False,
                            f"Count dropped {prev_count} -> {unique_urls}, but at least "
                            "one of the runs is marked incomplete; treat as incomplete scrape "
                            "rather than a confirmed portfolio reduction",
                            severity="warning",
                        )
                        incomplete = True
                    else:
                        _add_check(
                            checks,
                            "count_vs_previous",
                            True,
                            f"Count dropped {prev_count} -> {unique_urls} after complete "
                            "runs; likely a legitimate portfolio reduction",
                            severity="info",
                        )
                        anomalies.append(
                            f"Facility count decreased from previous complete scrape "
                            f"({prev_count} -> {unique_urls})"
                        )
                elif unique_urls > prev_count:
                    _add_check(
                        checks,
                        "count_vs_previous",
                        True,
                        f"Count increased {prev_count} -> {unique_urls}",
                    )
                else:
                    _add_check(
                        checks,
                        "count_vs_previous",
                        True,
                        f"Count unchanged vs previous scrape ({unique_urls})",
                    )

    if incomplete:
        status = "incomplete"
    elif any(not c["passed"] and c["severity"] == "error" for c in checks):
        status = "failed"
    elif anomalies or any(not c["passed"] for c in checks):
        status = "ok_with_anomalies"
    else:
        status = "ok"

    return ValidationReport(
        status=status,
        checks=checks,
        anomalies=anomalies,
        incomplete=incomplete,
    )
