"""Environment-driven configuration."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def modules() -> str:
    """Which parts of Takt this installation serves: 'all', or 'warehouse' for Takt
    Warehouse on its own (TAKT_MODULES=warehouse). Anything else is a mistake worth
    stopping for: a misspelt value would quietly serve everything."""
    value = _env("TAKT_MODULES").strip().lower() or "all"
    if value not in ("all", "warehouse"):
        raise ValueError(f"TAKT_MODULES must be 'all' or 'warehouse', not {value!r}")
    return value


def warehouse_only() -> bool:
    return modules() == "warehouse"


@dataclass
class Settings:
    # Business Central (SaaS) — OAuth2 client-credentials via Entra app registration
    bc_tenant_id: str = field(default_factory=lambda: _env("BC_TENANT_ID"))
    bc_environment: str = field(default_factory=lambda: _env("BC_ENVIRONMENT", "production"))
    bc_company: str = field(default_factory=lambda: _env("BC_COMPANY"))  # display name or id
    bc_client_id: str = field(default_factory=lambda: _env("BC_CLIENT_ID"))
    bc_client_secret: str = field(default_factory=lambda: _env("BC_CLIENT_SECRET"))
    bc_base_url: str = field(
        default_factory=lambda: _env("BC_BASE_URL", "https://api.businesscentral.dynamics.com/v2.0")
    )
    # Custom API route published by the Takt Connector AL extension
    bc_api_publisher: str = field(default_factory=lambda: _env("BC_API_PUBLISHER", "vss"))
    bc_api_group: str = field(default_factory=lambda: _env("BC_API_GROUP", "takt"))
    bc_api_version: str = field(default_factory=lambda: _env("BC_API_VERSION", "v1.0"))

    azure_ai_endpoint: str = field(default_factory=lambda: _env("AZURE_AI_ENDPOINT"))
    azure_ai_api_key: str = field(default_factory=lambda: _env("AZURE_AI_API_KEY"))
    azure_ai_deployment: str = field(default_factory=lambda: _env("AZURE_AI_DEPLOYMENT", "gpt-4o"))
    azure_ai_api_version: str = field(default_factory=lambda: _env("AZURE_AI_API_VERSION", "2024-10-21"))

    horizon_days: int = field(default_factory=lambda: int(_env("SCHEDULE_HORIZON_DAYS", "60")))
    solver_time_limit: int = field(default_factory=lambda: int(_env("SOLVER_TIME_LIMIT_SECONDS", "30")))

    def bc_configured(self) -> bool:
        return bool(self.bc_tenant_id and self.bc_client_id and self.bc_client_secret)


settings = Settings()
