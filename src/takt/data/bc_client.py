"""Minimal Business Central REST client: OAuth2 client-credentials + OData paging.

Talks to the custom API route published by the Takt Connector AL extension
(api/<publisher>/<group>/<version>) and to standard BC v2.0 endpoints for
company resolution.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Iterator, Optional
from urllib.parse import quote

import requests

from ..config import settings

_TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
_SCOPE = "https://api.businesscentral.dynamics.com/.default"


class BCClient:
    """Thread-unsafe, short-lived client; create one per load/writeback run."""

    def __init__(self) -> None:
        if not settings.bc_configured():
            raise RuntimeError(
                "Business Central not configured (set BC_TENANT_ID / BC_CLIENT_ID / "
                "BC_CLIENT_SECRET / BC_ENVIRONMENT / BC_COMPANY in .env)"
            )
        self._session = requests.Session()
        self._token: str = ""
        self._token_expires: float = 0.0
        self._company_id: str = ""

    # ---- auth -----------------------------------------------------------

    def _access_token(self) -> str:
        if self._token and time.time() < self._token_expires - 60:
            return self._token
        resp = requests.post(
            _TOKEN_URL.format(tenant=settings.bc_tenant_id),
            data={
                "grant_type": "client_credentials",
                "client_id": settings.bc_client_id,
                "client_secret": settings.bc_client_secret,
                "scope": _SCOPE,
            },
            timeout=30,
        )
        resp.raise_for_status()
        payload = resp.json()
        self._token = payload["access_token"]
        self._token_expires = time.time() + float(payload.get("expires_in", 3600))
        return self._token

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._access_token()}",
            "Accept": "application/json",
        }

    # ---- url helpers ----------------------------------------------------

    @property
    def _env_root(self) -> str:
        return f"{settings.bc_base_url}/{settings.bc_environment}/api"

    def company_id(self) -> str:
        """Resolve BC_COMPANY (display name or GUID) to the company id."""
        if self._company_id:
            return self._company_id
        wanted = settings.bc_company.strip()
        url = f"{self._env_root}/v2.0/companies"
        resp = self._session.get(url, headers=self._headers(), timeout=60)
        resp.raise_for_status()
        companies = resp.json().get("value", [])
        for c in companies:
            if wanted and wanted.lower() in (c.get("id", "").lower(), c.get("name", "").lower()):
                self._company_id = c["id"]
                return self._company_id
        if not wanted and len(companies) == 1:
            self._company_id = companies[0]["id"]
            return self._company_id
        names = ", ".join(c.get("name", "?") for c in companies)
        raise RuntimeError(f"Company '{wanted}' not found in environment "
                           f"'{settings.bc_environment}' (available: {names})")

    def _takt_url(self, entity_set: str) -> str:
        return (
            f"{self._env_root}/{settings.bc_api_publisher}/{settings.bc_api_group}/"
            f"{settings.bc_api_version}/companies({self.company_id()})/{entity_set}"
        )

    # ---- reads ----------------------------------------------------------

    def get_all(
        self,
        entity_set: str,
        select: Optional[str] = None,
        filter_: Optional[str] = None,
        page_size: int = 5000,
    ) -> list[dict[str, Any]]:
        """GET every row of a Takt API entity set, following @odata.nextLink."""
        return list(self.iter_rows(entity_set, select=select, filter_=filter_, page_size=page_size))

    def iter_rows(
        self,
        entity_set: str,
        select: Optional[str] = None,
        filter_: Optional[str] = None,
        page_size: int = 5000,
    ) -> Iterator[dict[str, Any]]:
        params: dict[str, str] = {}
        if select:
            params["$select"] = select
        if filter_:
            params["$filter"] = filter_
        url: Optional[str] = self._takt_url(entity_set)
        headers = {**self._headers(), "Prefer": f"odata.maxpagesize={page_size}"}
        while url:
            resp = self._session.get(url, headers=headers, params=params, timeout=120)
            params = {}  # nextLink already carries the query
            resp.raise_for_status()
            body = resp.json()
            yield from body.get("value", [])
            url = body.get("@odata.nextLink")

    def get_url(self, url: str) -> dict[str, Any]:
        """GET one record by the address Business Central gave for it (a create action's
        Location). Only this environment's own addresses are followed."""
        if not url.startswith(self._env_root):
            return {}
        resp = self._session.get(url, headers=self._headers(), timeout=60)
        return resp.json() if resp.ok else {}

    # ---- writes ---------------------------------------------------------

    def invoke_bound_action(
        self, entity_set: str, system_id: str, action: str, body: dict[str, Any]
    ) -> requests.Response:
        """POST a Microsoft.NAV bound action on one record of a Takt API page."""
        url = f"{self._takt_url(entity_set)}({system_id})/Microsoft.NAV.{quote(action)}"
        resp = self._session.post(
            url,
            headers={**self._headers(), "Content-Type": "application/json"},
            json=body,
            timeout=180,  # creating a shipment for many orders, or a pick, runs standard reports
        )
        return resp

    def patch_entity(self, entity_set: str, system_id: str, body: dict[str, Any]) -> requests.Response:
        """PATCH editable fields on one record of a Takt API page (runs field validation)."""
        return self._session.patch(
            f"{self._takt_url(entity_set)}({system_id})",
            headers={**self._headers(), "Content-Type": "application/json", "If-Match": "*"},
            json=body,
            timeout=60,
        )

    # ---- standard v2.0 API ------------------------------------------------

    def _standard_url(self, resource: str) -> str:
        return f"{self._env_root}/v2.0/companies({self.company_id()})/{resource}"

    def get_standard(self, resource: str, params: Optional[dict] = None) -> list[dict[str, Any]]:
        """GET rows from a standard BC v2.0 resource, following nextLink."""
        rows: list[dict[str, Any]] = []
        url: Optional[str] = self._standard_url(resource)
        q = dict(params or {})
        while url:
            resp = self._session.get(url, headers=self._headers(), params=q, timeout=120)
            q = {}
            resp.raise_for_status()
            body = resp.json()
            rows += body.get("value", [])
            url = body.get("@odata.nextLink")
        return rows

    def post_standard(self, resource: str, body: dict[str, Any]) -> requests.Response:
        """POST (create) on a standard BC v2.0 resource."""
        return self._session.post(
            self._standard_url(resource),
            headers={**self._headers(), "Content-Type": "application/json"},
            json=body,
            timeout=60,
        )


def configured() -> bool:
    return settings.bc_configured()


def parse_dt(value) -> Optional[datetime]:
    """OData date / dateTimeOffset string -> naive datetime, dropping sentinels."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.year <= 1900:  # 0001-01-01 / 1753-01-01 "no date"
        return None
    return parsed.replace(tzinfo=None)


def fnum(row: dict, key: str) -> float:
    try:
        return float(row.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0
