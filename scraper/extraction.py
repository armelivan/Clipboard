"""Extract facility fields from detail pages."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from bs4 import BeautifulSoup, Tag

from scraper.client import HttpClient

logger = logging.getLogger(__name__)

CITY_STATE_ZIP_RE = re.compile(
    r"^(?P<city>.+?),\s*(?P<state>[A-Za-z]{2})\s+(?P<zip>\d{5}(?:-\d{4})?)\s*$"
)


@dataclass
class FacilityRecord:
    name: Optional[str]
    street_address: Optional[str]
    city: Optional[str]
    state: Optional[str]
    zip: Optional[str]
    care_offerings: list[str]
    phone: Optional[str]
    administrator: Optional[str]
    source_url: str
    extraction_status: str
    missing_fields: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    anomalies: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "street_address": self.street_address,
            "city": self.city,
            "state": self.state,
            "zip": self.zip,
            "care_offerings": self.care_offerings,
            "phone": self.phone,
            "administrator": self.administrator,
            "source_url": self.source_url,
            "extraction_status": self.extraction_status,
            "missing_fields": self.missing_fields,
            "errors": self.errors,
            "anomalies": self.anomalies,
        }


def _dd_for_label(detail: Tag, label: str) -> Optional[Tag]:
    for dt in detail.find_all("dt"):
        if dt.get_text(strip=True).casefold() == label.casefold():
            sibling = dt.find_next_sibling("dd")
            return sibling if isinstance(sibling, Tag) else None
    return None


def _parse_address(dd: Optional[Tag]) -> tuple[Optional[str], Optional[str], Optional[str], Optional[str], list[str]]:
    errors: list[str] = []
    if dd is None:
        return None, None, None, None, ["Address definition list entry missing"]

    # Prefer <br>-separated lines; fall back to newline / text split.
    if dd.find("br"):
        parts = [part.strip() for part in dd.stripped_strings]
    else:
        text = dd.get_text("\n", strip=True)
        parts = [line.strip() for line in text.splitlines() if line.strip()]

    if len(parts) < 2:
        errors.append(f"Unexpected address format: {parts!r}")
        street = parts[0] if parts else None
        return street, None, None, None, errors

    street = parts[0]
    locality = parts[1]
    match = CITY_STATE_ZIP_RE.match(locality)
    if not match:
        errors.append(f"Could not parse city/state/ZIP from: {locality!r}")
        return street, None, None, None, errors

    return (
        street,
        match.group("city"),
        match.group("state").upper(),
        match.group("zip"),
        errors,
    )


def _parse_care_offerings(dd: Optional[Tag]) -> list[str]:
    if dd is None:
        return []
    badges = [badge.get_text(strip=True) for badge in dd.select(".badge")]
    if badges:
        return badges
    text = dd.get_text(" ", strip=True)
    return [text] if text else []


def extract_facility(client: HttpClient, url: str) -> FacilityRecord:
    errors: list[str] = []
    anomalies: list[str] = []

    try:
        response = client.get(url)
        soup = BeautifulSoup(response.text, "lxml")
    except Exception as exc:  # noqa: BLE001
        logger.exception("Failed to fetch facility page %s", url)
        return FacilityRecord(
            name=None,
            street_address=None,
            city=None,
            state=None,
            zip=None,
            care_offerings=[],
            phone=None,
            administrator=None,
            source_url=url,
            extraction_status="fetch_failed",
            missing_fields=[
                "name",
                "street_address",
                "city",
                "state",
                "zip",
                "care_offerings",
                "phone",
            ],
            errors=[str(exc)],
            anomalies=[],
        )

    name_tag = soup.select_one("div.wrap > h1") or soup.find("h1")
    name = name_tag.get_text(strip=True) if name_tag else None
    if not name:
        errors.append("Missing facility name (h1)")

    detail = soup.select_one("dl.detail")
    if detail is None:
        errors.append("Missing dl.detail; page structure may have changed")
        return FacilityRecord(
            name=name,
            street_address=None,
            city=None,
            state=None,
            zip=None,
            care_offerings=[],
            phone=None,
            administrator=None,
            source_url=url,
            extraction_status="structure_error",
            missing_fields=[
                "street_address",
                "city",
                "state",
                "zip",
                "care_offerings",
                "phone",
            ],
            errors=errors,
            anomalies=anomalies,
        )

    street, city, state, zip_code, address_errors = _parse_address(
        _dd_for_label(detail, "Address")
    )
    errors.extend(address_errors)

    care_offerings = _parse_care_offerings(_dd_for_label(detail, "Care Offerings"))

    phone_dd = _dd_for_label(detail, "Phone")
    phone = phone_dd.get_text(strip=True) if phone_dd else None

    admin_dd = _dd_for_label(detail, "Administrator")
    administrator = admin_dd.get_text(strip=True) if admin_dd else None

    # Administrator is optional by requirement; everything else is expected.
    required = {
        "name": name,
        "street_address": street,
        "city": city,
        "state": state,
        "zip": zip_code,
        "care_offerings": care_offerings or None,
        "phone": phone,
    }
    missing = [field for field, value in required.items() if not value]

    if name and "bellhaven" not in name.casefold():
        anomalies.append("Name does not include Bellhaven branding")

    if missing and errors:
        status = "partial"
    elif missing:
        status = "partial"
    elif errors:
        status = "partial"
    else:
        status = "ok"

    return FacilityRecord(
        name=name,
        street_address=street,
        city=city,
        state=state,
        zip=zip_code,
        care_offerings=care_offerings,
        phone=phone,
        administrator=administrator,
        source_url=url,
        extraction_status=status,
        missing_fields=missing,
        errors=errors,
        anomalies=anomalies,
    )


def extract_facilities(client: HttpClient, urls: list[str]) -> list[FacilityRecord]:
    records: list[FacilityRecord] = []
    for index, url in enumerate(urls, start=1):
        logger.info("Extracting %s/%s: %s", index, len(urls), url)
        records.append(extract_facility(client, url))
    return records
