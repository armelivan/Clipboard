"""Reusable CRM API client (communication only; no business/matching logic)."""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Optional
from urllib.parse import urljoin

import requests
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

DEFAULT_API_BASE = "https://analyst-assessment-production.up.railway.app/api/v1"
DEFAULT_TIMEOUT = 30
DEFAULT_MAX_GET_RETRIES = 3
DEFAULT_BACKOFF_SECONDS = 1.5
DEFAULT_PAGE_SIZE = 50

ACCOUNT_FILTERS = frozenset({"q", "city", "state", "zip", "street", "parent_id"})


class CrmApiError(Exception):
    """Raised when the CRM API returns an error or an unexpected payload."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        payload: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


class CrmClient:
    """Thin Requests wrapper around the Bellhaven CRM sandbox API."""

    def __init__(
        self,
        token: Optional[str] = None,
        base_url: str = DEFAULT_API_BASE,
        timeout: float = DEFAULT_TIMEOUT,
        max_get_retries: int = DEFAULT_MAX_GET_RETRIES,
        backoff_seconds: float = DEFAULT_BACKOFF_SECONDS,
        session: Optional[requests.Session] = None,
    ) -> None:
        resolved = token if token is not None else os.getenv("CRM_API_TOKEN", "")
        if not resolved:
            raise CrmApiError(
                "CRM_API_TOKEN is missing. Set it in the environment or .env file."
            )

        self.base_url = base_url.rstrip("/") + "/"
        self.timeout = timeout
        self.max_get_retries = max_get_retries
        self.backoff_seconds = backoff_seconds
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {resolved}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "BellhavenCrmClient/0.1 (assessment)",
            }
        )

    # --- low-level HTTP -----------------------------------------------------

    def _url(self, path: str) -> str:
        return urljoin(self.base_url, path.lstrip("/"))

    def _raise_for_response(self, response: requests.Response) -> None:
        if response.ok:
            return
        try:
            payload: Any = response.json()
        except ValueError:
            payload = response.text
        raise CrmApiError(
            f"CRM API {response.request.method} {response.url} failed "
            f"with status {response.status_code}",
            status_code=response.status_code,
            payload=payload,
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        retry: bool = False,
    ) -> Any:
        url = self._url(path)
        attempts = self.max_get_retries if retry else 1
        last_error: Optional[Exception] = None

        for attempt in range(1, attempts + 1):
            try:
                logger.debug("%s %s params=%s attempt=%s/%s", method, path, params, attempt, attempts)
                response = self.session.request(
                    method,
                    url,
                    params=params or None,
                    json=json_body,
                    timeout=self.timeout,
                )
                self._raise_for_response(response)
                if response.status_code == 204 or not response.content:
                    return None
                return response.json()
            except (requests.RequestException, CrmApiError) as exc:
                last_error = exc
                # Retry only transient transport failures and 5xx on GET-like calls.
                retryable = False
                if isinstance(exc, requests.RequestException):
                    retryable = True
                elif isinstance(exc, CrmApiError) and exc.status_code and exc.status_code >= 500:
                    retryable = True

                if not retry or not retryable or attempt >= attempts:
                    raise

                logger.warning(
                    "Retryable CRM request failure on %s %s (attempt %s/%s): %s",
                    method,
                    path,
                    attempt,
                    attempts,
                    exc,
                )
                time.sleep(self.backoff_seconds * attempt)

        raise CrmApiError(f"CRM request failed after retries: {last_error}")

    def _get(self, path: str, **params: Any) -> Any:
        clean = {k: v for k, v in params.items() if v is not None and v != ""}
        return self._request("GET", path, params=clean, retry=True)

    def _post(self, path: str, payload: dict[str, Any]) -> Any:
        return self._request("POST", path, json_body=payload, retry=False)

    def _patch(self, path: str, payload: dict[str, Any]) -> Any:
        return self._request("PATCH", path, json_body=payload, retry=False)

    @staticmethod
    def _parse_page(payload: Any) -> tuple[list[dict[str, Any]], int, int, int]:
        if not isinstance(payload, dict):
            raise CrmApiError("Expected paginated object payload", payload=payload)
        data = payload.get("data")
        if not isinstance(data, list):
            raise CrmApiError("Paginated payload missing data list", payload=payload)
        try:
            page = int(payload["page"])
            page_size = int(payload["page_size"])
            total = int(payload["total"])
        except (KeyError, TypeError, ValueError) as exc:
            raise CrmApiError(
                "Paginated payload missing page/page_size/total",
                payload=payload,
            ) from exc
        return data, page, page_size, total

    def _paginate(
        self,
        path: str,
        *,
        page_size: int = DEFAULT_PAGE_SIZE,
        **filters: Any,
    ) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        page = 1
        reported_total: Optional[int] = None

        while True:
            payload = self._get(path, page=page, page_size=page_size, **filters)
            rows, current_page, current_size, total = self._parse_page(payload)
            if reported_total is None:
                reported_total = total
            elif reported_total != total:
                raise CrmApiError(
                    f"Pagination total changed mid-fetch ({reported_total} -> {total})",
                    payload=payload,
                )

            collected.extend(rows)
            logger.info(
                "Fetched %s page %s (size=%s, batch=%s, collected=%s/%s)",
                path,
                current_page,
                current_size,
                len(rows),
                len(collected),
                total,
            )

            if len(collected) >= total or not rows:
                break
            page += 1
            if page > 10_000:
                raise CrmApiError(f"Pagination safety stop on {path}")

        if reported_total is not None and len(collected) != reported_total:
            raise CrmApiError(
                f"Incomplete pagination for {path}: got {len(collected)} of {reported_total}"
            )
        return collected

    # --- public API ---------------------------------------------------------

    def get_me(self) -> dict[str, Any]:
        payload = self._get("me")
        if not isinstance(payload, dict):
            raise CrmApiError("Unexpected /me payload", payload=payload)
        return payload

    def list_accounts(
        self,
        *,
        page: int = 1,
        page_size: int = DEFAULT_PAGE_SIZE,
        **filters: Any,
    ) -> dict[str, Any]:
        unknown = set(filters) - ACCOUNT_FILTERS
        if unknown:
            raise ValueError(f"Unsupported account filters: {sorted(unknown)}")
        payload = self._get(
            "accounts",
            page=page,
            page_size=page_size,
            **filters,
        )
        # Validate shape but return the full page object unchanged.
        self._parse_page(payload)
        return payload

    def get_all_accounts(
        self,
        *,
        page_size: int = DEFAULT_PAGE_SIZE,
        **filters: Any,
    ) -> list[dict[str, Any]]:
        unknown = set(filters) - ACCOUNT_FILTERS
        if unknown:
            raise ValueError(f"Unsupported account filters: {sorted(unknown)}")
        return self._paginate("accounts", page_size=page_size, **filters)

    def get_account(self, account_id: str) -> dict[str, Any]:
        payload = self._get(f"accounts/{account_id}")
        if not isinstance(payload, dict):
            raise CrmApiError("Unexpected account payload", payload=payload)
        return payload

    def find_parent_account(self, name: str) -> dict[str, Any]:
        """Resolve a corporate parent by name without hardcoding account IDs.

        Preference order among search hits:
        1. Exact name match (case-insensitive), preferring records with no parent_id
        2. Name containing '(Parent Account)' with no parent_id
        3. Any exact name match
        4. Single unambiguous no-parent hit whose name contains the query
        """
        query = name.strip()
        if not query:
            raise ValueError("find_parent_account requires a non-empty name")

        # Search with q, then fall back to a full scan filter in memory if needed.
        candidates = self.get_all_accounts(q=query)
        if not candidates:
            candidates = [
                account
                for account in self.get_all_accounts()
                if query.casefold() in str(account.get("name", "")).casefold()
            ]

        if not candidates:
            raise CrmApiError(f"No accounts matched parent name search: {query!r}")

        def _no_parent(account: dict[str, Any]) -> bool:
            parent_id = account.get("parent_id")
            return parent_id in (None, "")

        def _name(account: dict[str, Any]) -> str:
            return str(account.get("name") or "")

        exact = [
            a for a in candidates if _name(a).casefold() == query.casefold()
        ]
        exact_roots = [a for a in exact if _no_parent(a)]
        if len(exact_roots) == 1:
            return exact_roots[0]
        if len(exact_roots) > 1:
            raise CrmApiError(
                f"Multiple root accounts exactly named {query!r}",
                payload=[a.get("account_id") for a in exact_roots],
            )

        labeled = [
            a
            for a in candidates
            if _no_parent(a) and "(parent account)" in _name(a).casefold()
            and query.casefold() in _name(a).casefold()
        ]
        if len(labeled) == 1:
            return labeled[0]
        if len(labeled) > 1:
            raise CrmApiError(
                f"Multiple parent-labeled accounts matched {query!r}",
                payload=[a.get("account_id") for a in labeled],
            )

        if len(exact) == 1:
            return exact[0]

        root_partial = [
            a
            for a in candidates
            if _no_parent(a) and query.casefold() in _name(a).casefold()
        ]
        if len(root_partial) == 1:
            return root_partial[0]

        raise CrmApiError(
            f"Could not uniquely resolve parent account for {query!r} "
            f"({len(candidates)} candidates)",
            payload=[
                {"account_id": a.get("account_id"), "name": a.get("name"), "parent_id": a.get("parent_id")}
                for a in candidates[:20]
            ],
        )

    def create_account(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise TypeError("create_account payload must be a dict")
        result = self._post("accounts", payload)
        if not isinstance(result, dict):
            raise CrmApiError("Unexpected create_account response", payload=result)
        return result

    def update_account(self, account_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise TypeError("update_account payload must be a dict")
        result = self._patch(f"accounts/{account_id}", payload)
        if not isinstance(result, dict):
            raise CrmApiError("Unexpected update_account response", payload=result)
        return result

    def get_account_contacts(
        self,
        account_id: str,
        *,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> list[dict[str, Any]]:
        return self._paginate(
            "contacts",
            page_size=page_size,
            account_id=account_id,
        )


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )


def run_readonly_validation() -> int:
    """Live read-only checks. Never mutates CRM records."""
    from pathlib import Path

    load_dotenv(Path(__file__).resolve().parent / ".env")
    _configure_logging()
    client = CrmClient()

    print("=== CRM client read-only validation ===")

    me = client.get_me()
    print(f"Auth OK: candidate={me.get('candidate')!r} message={me.get('message')!r}")

    page = client.list_accounts(page=1, page_size=10)
    print(
        f"list_accounts page=1: returned={len(page['data'])} "
        f"page_size={page['page_size']} total={page['total']}"
    )

    accounts = client.get_all_accounts()
    print(f"get_all_accounts: {len(accounts)} accounts (expected total={page['total']})")
    if len(accounts) != page["total"]:
        print("ERROR: pagination incomplete")
        return 1

    parent_name = os.getenv("EXPECTED_PARENT_NAME", "Bellhaven Senior Living")
    parent = client.find_parent_account(parent_name)
    print(
        f"Bellhaven parent resolved: id={parent.get('account_id')} "
        f"name={parent.get('name')!r} parent_id={parent.get('parent_id')!r}"
    )

    sample = accounts[0]
    detail = client.get_account(sample["account_id"])
    print(
        f"get_account: id={detail.get('account_id')} name={detail.get('name')!r} "
        f"fields={len(detail)}"
    )

    contacts = client.get_account_contacts(sample["account_id"])
    print(f"get_account_contacts({sample['account_id']}): {len(contacts)} contact(s)")
    if contacts:
        c0 = contacts[0]
        print(
            f"  sample contact: id={c0.get('contact_id')} name={c0.get('name')!r} "
            f"title={c0.get('title')!r}"
        )

    # Field preservation sanity: list row keys should appear on detail.
    missing_on_detail = [k for k in sample.keys() if k not in detail]
    if missing_on_detail:
        print(f"WARNING: detail missing keys present on list row: {missing_on_detail}")
    else:
        print("Field preservation: list keys present on detail account payload")

    print("Validation complete (read-only; no writes performed).")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_readonly_validation())
