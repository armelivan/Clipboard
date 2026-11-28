"""Discover facility detail URLs from the homepage and community directory."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from scraper.client import HttpClient

logger = logging.getLogger(__name__)

FACILITY_PATH_RE = re.compile(r"^/communities/[^/?#]+/?$")
PAGE_LABEL_RE = re.compile(r"Page\s+(\d+)\s*/\s*(\d+)", re.IGNORECASE)
CLAIMED_COUNT_RE = re.compile(r"serve\s+(\d+)\s+communities", re.IGNORECASE)


@dataclass
class DiscoveryResult:
    facility_urls: list[str]
    directory_urls: list[str]
    homepage_only_urls: list[str]
    pages_visited: int
    reported_total_pages: Optional[int]
    claimed_community_count: Optional[int]
    errors: list[str] = field(default_factory=list)
    structural_warnings: list[str] = field(default_factory=list)


def _normalize_facility_url(base_url: str, href: str) -> Optional[str]:
    absolute = urljoin(base_url + "/", href)
    parsed = urlparse(absolute)
    if not FACILITY_PATH_RE.match(parsed.path):
        return None
    # Drop query/fragment; keep stable canonical URL.
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"


def _extract_facility_links(soup: BeautifulSoup, base_url: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        url = _normalize_facility_url(base_url, anchor["href"])
        if url and url not in seen:
            seen.add(url)
            found.append(url)
    return found


def _parse_page_label(pager) -> tuple[Optional[int], Optional[int]]:
    if pager is None:
        return None, None
    text = pager.get_text(" ", strip=True)
    match = PAGE_LABEL_RE.search(text)
    if not match:
        return None, None
    return int(match.group(1)), int(match.group(2))


def _find_next_page_href(pager) -> Optional[str]:
    if pager is None:
        return None
    for anchor in pager.find_all("a", href=True):
        label = anchor.get_text(" ", strip=True).lower()
        if "next" in label or "→" in label or "»" in label:
            return anchor["href"]
    return None


def discover_facilities(client: HttpClient) -> DiscoveryResult:
    errors: list[str] = []
    warnings: list[str] = []

    claimed_count: Optional[int] = None
    homepage_urls: list[str] = []

    try:
        homepage = client.get("/")
        homepage_soup = BeautifulSoup(homepage.text, "lxml")
        claimed_match = CLAIMED_COUNT_RE.search(homepage_soup.get_text(" ", strip=True))
        if claimed_match:
            claimed_count = int(claimed_match.group(1))
        homepage_urls = _extract_facility_links(homepage_soup, client.base_url)
        logger.info("Homepage facility links: %s", len(homepage_urls))
    except Exception as exc:  # noqa: BLE001 - surface discovery failure cleanly
        errors.append(f"Homepage fetch/parse failed: {exc}")
        logger.exception("Homepage discovery failed")

    directory_urls: list[str] = []
    directory_seen: set[str] = set()
    pages_visited = 0
    reported_total_pages: Optional[int] = None
    next_path: Optional[str] = "/communities"
    visited_page_keys: set[str] = set()

    while next_path is not None:
        page_key = next_path
        if page_key in visited_page_keys:
            warnings.append(f"Pagination loop detected at {page_key}; stopping.")
            break
        visited_page_keys.add(page_key)

        try:
            response = client.get(next_path)
            soup = BeautifulSoup(response.text, "lxml")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Directory page fetch failed ({next_path}): {exc}")
            logger.exception("Directory page failed: %s", next_path)
            break

        pages_visited += 1
        cardgrid = soup.select_one(".cardgrid")
        if cardgrid is None:
            warnings.append(
                f"Expected .cardgrid on directory page {next_path}; structure may have changed."
            )

        page_links = []
        if cardgrid is not None:
            for anchor in cardgrid.select("h3 a[href]"):
                url = _normalize_facility_url(client.base_url, anchor["href"])
                if url:
                    page_links.append(url)
        else:
            # Fallback if card markup changes but facility links remain.
            page_links = _extract_facility_links(soup, client.base_url)

        if not page_links and pages_visited == 1:
            warnings.append("Directory first page returned zero facility links.")

        for url in page_links:
            if url not in directory_seen:
                directory_seen.add(url)
                directory_urls.append(url)

        pager = soup.select_one(".pager")
        current_page, total_pages = _parse_page_label(pager)
        if total_pages is not None:
            reported_total_pages = total_pages
        if pager is None and pages_visited == 1:
            # Single-page directory is valid; note absence only once.
            logger.info("No pager found; treating directory as a single page.")

        next_href = _find_next_page_href(pager)
        if next_href:
            next_path = next_href
        else:
            if (
                reported_total_pages is not None
                and current_page is not None
                and current_page < reported_total_pages
            ):
                warnings.append(
                    f"Pager reports page {current_page}/{reported_total_pages} but no Next link."
                )
            next_path = None

        # Safety valve against unbounded pagination if structure changes badly.
        if reported_total_pages is not None and pages_visited > reported_total_pages + 2:
            warnings.append(
                f"Visited {pages_visited} pages which exceeds reported total "
                f"{reported_total_pages}; stopping."
            )
            break
        if pages_visited > 200:
            errors.append("Pagination exceeded hard safety limit of 200 pages; aborting.")
            break

    if reported_total_pages is not None and pages_visited < reported_total_pages:
        errors.append(
            f"Incomplete pagination: visited {pages_visited} of {reported_total_pages} reported pages."
        )

    homepage_set = set(homepage_urls)
    directory_set = set(directory_urls)
    homepage_only = sorted(homepage_set - directory_set)
    all_urls = sorted(homepage_set | directory_set)

    logger.info(
        "Discovery complete: %s unique facilities (%s directory, %s homepage-only)",
        len(all_urls),
        len(directory_urls),
        len(homepage_only),
    )

    return DiscoveryResult(
        facility_urls=all_urls,
        directory_urls=directory_urls,
        homepage_only_urls=homepage_only,
        pages_visited=pages_visited,
        reported_total_pages=reported_total_pages,
        claimed_community_count=claimed_count,
        errors=errors,
        structural_warnings=warnings,
    )
