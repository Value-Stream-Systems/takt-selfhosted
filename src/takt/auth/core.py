"""Identity, configuration, signed cookies and PIN hashing. No I/O beyond the environment."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass, field
from typing import Optional

ROLES = ("Admin", "Planner", "Supervisor", "Viewer")
SESSION_COOKIE = "takt_session"
FLOW_COOKIE = "takt_flow"
SESSION_SECONDS = 12 * 3600
FLOW_SECONDS = 600
DEVICE_HEADER = "x-takt-device"
WORKER_HEADER = "x-takt-worker"
_PIN_ROUNDS = 200_000


@dataclass(frozen=True)
class Identity:
    kind: str  # "open" (authentication off) | "user" | "device"
    name: str = ""
    user_id: str = ""
    tenant_id: str = ""
    roles: frozenset = field(default_factory=frozenset)
    device_id: str = ""
    badge: str = ""  # the worker signed in on a device

    def has(self, *roles: str) -> bool:
        return self.kind == "open" or "Admin" in self.roles or any(r in self.roles for r in roles)


OPEN = Identity(kind="open", name="local", roles=frozenset(ROLES))


@dataclass(frozen=True)
class EntraConfig:
    client_id: str
    client_secret: str
    tenant_id: str
    authority: str

    @property
    def ready(self) -> bool:
        return bool(self.client_id and self.client_secret and self.tenant_id)

    @property
    def issuer(self) -> str:
        return f"{self.authority}/{self.tenant_id}/v2.0"

    def endpoint(self, name: str) -> str:
        return f"{self.authority}/{self.tenant_id}/oauth2/v2.0/{name}"


def entra() -> EntraConfig:
    env = os.environ.get
    return EntraConfig(
        client_id=env("TAKT_ENTRA_CLIENT_ID", "").strip(),
        client_secret=env("TAKT_ENTRA_CLIENT_SECRET", "").strip(),
        tenant_id=env("TAKT_ENTRA_TENANT_ID", "").strip().lower(),
        # sovereign clouds use another host, e.g. https://login.microsoftonline.us
        authority=env("TAKT_ENTRA_AUTHORITY", "https://login.microsoftonline.com").strip().rstrip("/"),
    )


def mode() -> str:
    """'entra' when sign-in is required, 'off' otherwise. TAKT_AUTH overrides."""
    explicit = os.environ.get("TAKT_AUTH", "").strip().lower()
    if explicit in ("off", "entra"):
        return explicit
    return "entra" if os.environ.get("TAKT_ENTRA_CLIENT_ID", "").strip() else "off"


# ---- signed values (cookies) -------------------------------------------------------

def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(payload: dict, secret: bytes, seconds: int) -> str:
    body = _b64(json.dumps({**payload, "exp": int(time.time()) + seconds}, separators=(",", ":")).encode())
    mac = _b64(hmac.new(secret, body.encode(), hashlib.sha256).digest())
    return f"{body}.{mac}"


def unsign(value: Optional[str], secret: bytes) -> Optional[dict]:
    """The payload, or None when the value is missing, altered or expired."""
    if not value or "." not in value:
        return None
    body, _, mac = value.rpartition(".")
    want = _b64(hmac.new(secret, body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(mac, want):
        return None
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("exp", 0) < time.time():
        return None
    return payload


def jwt_claims(token: str) -> dict:
    """Payload of a JWT, unverified. Only for tokens fetched straight from the
    identity provider's token endpoint over TLS, which is what vouches for them."""
    try:
        claims = json.loads(_unb64(token.split(".")[1]))
    except (IndexError, ValueError, UnicodeDecodeError):
        return {}
    return claims if isinstance(claims, dict) else {}


# ---- tokens and PINs ----------------------------------------------------------------

def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I


def new_pairing_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))


def normalise_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def valid_pin(pin: str) -> bool:
    return pin.isascii() and pin.isdigit() and 4 <= len(pin) <= 8


def hash_pin(pin: str, salt: Optional[bytes] = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, _PIN_ROUNDS)
    return salt.hex(), digest.hex()


def check_pin(pin: str, salt_hex: str, hash_hex: str) -> bool:
    _, got = hash_pin(pin, bytes.fromhex(salt_hex))
    return hmac.compare_digest(got, hash_hex)


# ---- who may do what ------------------------------------------------------------------

# no sign-in at all: the sign-in flow itself, static files, the handheld page shell,
# device pairing, and the shop-floor kiosk (left open until kiosks are paired too)
_PUBLIC_PREFIXES = ("/auth/", "/assets/", "/api/floor/")
_PUBLIC_PATHS = {"/takt.svg", "/floor", "/warehouse/tasks", "/api/auth/status", "/api/auth/devices/pair",
                 "/favicon.ico"}
# a paired device may call these; the task ones also need a signed-in worker
_DEVICE_PATHS = {"/api/auth/me", "/api/auth/worker/login", "/api/auth/worker/logout", "/api/warehouse/workers"}
_WORKER_PREFIXES = ("/api/warehouse/workers/", "/api/warehouse/tasks/")


def is_public(path: str) -> bool:
    return path in _PUBLIC_PATHS or path.startswith(_PUBLIC_PREFIXES)


def device_allowed(method: str, path: str) -> str:
    """'' = not for devices, 'device' = paired device is enough, 'worker' = needs badge + PIN."""
    if path in _DEVICE_PATHS:
        return "device"
    if path.startswith(_WORKER_PREFIXES):
        tail = path.rsplit("/", 1)[-1]
        if (method == "GET" and tail not in ("post", "sync")) or (method == "POST" and tail in ("start", "confirm", "skip")):
            return "worker"
    return ""


def role_needed(method: str, path: str) -> tuple[str, ...]:
    """Roles (any one) a signed-in user needs. Reading needs any Takt role."""
    if method in ("GET", "HEAD", "OPTIONS") or path == "/api/warehouse/ai/ask":
        return ROLES
    if path.startswith(("/api/warehouse/", "/api/auth/")):
        return ("Supervisor",)
    return ("Planner",)
