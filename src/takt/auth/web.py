"""HTTP side of authentication: the gate every request passes, the Entra
sign-in routes, and /api/auth (pairing, devices, worker PINs).

Sign-in is OpenID Connect authorization-code flow with PKCE against the
client's own Entra tenant. The ID token comes straight from the token endpoint
over TLS; Takt then checks audience, issuer, tenant, nonce and expiry itself,
so an instance only ever accepts users of the one tenant it is configured for.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import os
import secrets
import time
from collections import deque
from typing import Callable, Optional
from urllib.parse import quote, urlencode

import requests
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel

from . import core
from .core import Identity
from .store import AuthStore, PAIRING_MINUTES, PIN_LOCK_MINUTES

pages = APIRouter(prefix="/auth", include_in_schema=False)
router = APIRouter(prefix="/api/auth", tags=["auth"])

_store: Optional[AuthStore] = None
_worker_lookup: Callable[[str], Optional[dict]] = lambda badge: None
_pair_failures: deque = deque()
_PAIR_FAILURES_PER_MINUTE = 10


def configure(worker_lookup: Optional[Callable[[str], Optional[dict]]] = None,
              store: Optional[AuthStore] = None) -> None:
    global _worker_lookup, _store
    if worker_lookup is not None:
        _worker_lookup = worker_lookup
    _store = store
    _pair_failures.clear()


def get_store() -> AuthStore:
    global _store
    if _store is None:
        _store = AuthStore()
    return _store


def public_url(request: Request) -> str:
    """Where browsers reach this instance (the app itself sits behind an HTTPS ingress)."""
    fixed = os.environ.get("TAKT_PUBLIC_URL", "").strip().rstrip("/")
    if fixed:
        return fixed
    proto = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
    host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc))
    return f"{proto}://{host.split(',')[0].strip()}"


def _page(title: str, body: str, status: int = 200, link: str = "", label: str = "") -> HTMLResponse:
    action = f'<p><a href="{html.escape(link, quote=True)}">{html.escape(label)}</a></p>' if link else ""
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>Takt · {html.escape(title)}</title>"
        "<body style=\"margin:0;background:#12151a;color:#e8ecf2;font:15px/1.5 'Segoe UI',system-ui,sans-serif\">"
        "<div style='max-width:460px;margin:14vh auto;padding:0 24px'>"
        "<p style='font-size:18px;font-weight:700'>Takt</p>"
        f"<h1 style='font-size:22px'>{html.escape(title)}</h1><p style='color:#93a0b2'>{html.escape(body)}</p>"
        f"<style>a{{color:#f0a638}}</style>{action}</div>",
        status_code=status,
    )


def _safe_next(target: str) -> str:
    """Only ever redirect back into this site."""
    return target if target.startswith("/") and not target.startswith(("//", "/\\")) else "/"


# ---- the gate ------------------------------------------------------------------------

def identify(request: Request) -> Optional[Identity]:
    device_token = request.headers.get(core.DEVICE_HEADER, "")
    if device_token:  # a request that claims to be a scanner is judged as one, never by a cookie
        store = get_store()
        device = store.device_by_token(device_token)
        if device is None:
            return None
        worker = request.headers.get(core.WORKER_HEADER, "")
        return Identity(kind="device", name=device["name"], device_id=device["id"],
                        badge=store.session_badge(device["id"], worker) if worker else "")
    session = core.unsign(request.cookies.get(core.SESSION_COOKIE), get_store().session_secret())
    if not session or session.get("tid") != core.entra().tenant_id:
        return None
    return Identity(kind="user", name=session.get("name", ""), user_id=session.get("sub", ""),
                    tenant_id=session["tid"], roles=frozenset(session.get("roles", [])))


async def gate(request: Request, call_next) -> Response:
    if core.mode() == "off":
        request.state.identity = core.OPEN
        return await call_next(request)
    path, method = request.url.path, request.method
    ident = identify(request)
    request.state.identity = ident
    if core.is_public(path):
        return await call_next(request)
    is_page = method == "GET" and not path.startswith("/api/")
    if ident is None:
        if is_page:
            target = path + (f"?{request.url.query}" if request.url.query else "")
            return RedirectResponse(f"/auth/login?next={quote(target, safe='')}", status_code=302)
        return JSONResponse({"detail": "Sign in required"}, status_code=401)
    if ident.kind == "device":
        need = core.device_allowed(method, path)
        if not need:
            return JSONResponse({"detail": "Not available to scanners"}, status_code=403)
        if need == "worker" and not ident.badge:
            return JSONResponse({"detail": "Sign in with badge and PIN"}, status_code=401)
        return await call_next(request)
    if not ident.roles:
        detail = "Your account has no Takt role. Ask your administrator to assign one in Microsoft Entra."
        if is_page:
            return _page("No access", detail, 403, "/auth/logout", "Sign out")
        return JSONResponse({"detail": detail}, status_code=403)
    needed = core.role_needed(method, path)
    if not ident.has(*needed):
        return JSONResponse({"detail": f"This needs the {' or '.join(needed)} role"}, status_code=403)
    return await call_next(request)


def current(request: Request) -> Identity:
    return getattr(request.state, "identity", None) or core.OPEN


async def worker_guard(request: Request) -> None:
    """A scanner may only act for the worker signed in on it."""
    ident = getattr(request.state, "identity", None)
    if ident is None or ident.kind != "device":
        return
    asked = request.path_params.get("badge") or request.query_params.get("badge")
    if asked is None and request.method == "POST":
        try:
            body = await request.json()
            asked = body.get("badge") if isinstance(body, dict) else None
        except Exception:
            asked = None
    if str(asked or "").strip() != ident.badge:
        raise HTTPException(403, "This scanner is signed in as another worker")


# ---- Entra sign-in ---------------------------------------------------------------------

def _post_token(url: str, form: dict) -> dict:
    resp = requests.post(url, data=form, timeout=30)
    try:
        return resp.json()
    except ValueError:
        return {"error": f"HTTP {resp.status_code}"}


def check_claims(claims: dict, cfg: core.EntraConfig, nonce: str) -> str:
    """'' when the ID token is for this app, this tenant and this sign-in; else why not."""
    if claims.get("aud") != cfg.client_id:
        return "The sign-in was issued for a different application."
    if str(claims.get("tid", "")).lower() != cfg.tenant_id or str(claims.get("iss", "")).lower() != cfg.issuer.lower():
        return "Your account belongs to a different organisation than this Takt instance."
    if not nonce or not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        return "The sign-in could not be matched to this browser. Try again."
    if float(claims.get("exp", 0)) < time.time() - 300:
        return "The sign-in has expired. Try again."
    return ""


def _cookie(resp: Response, request: Request, name: str, value: str, seconds: int, path: str = "/") -> None:
    resp.set_cookie(name, value, max_age=seconds, httponly=True, samesite="lax", path=path,
                    secure=public_url(request).startswith("https://"))


@pages.get("/login")
def login(request: Request, next: str = "/") -> Response:
    target = _safe_next(next)
    if core.mode() == "off":
        return RedirectResponse(target, status_code=302)
    cfg = core.entra()
    if not cfg.ready:
        return _page("Sign-in is not configured",
                     "This Takt instance requires sign-in but has no Microsoft Entra settings yet.", 503)
    state, nonce, verifier = (secrets.token_urlsafe(24) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urlencode({
        "client_id": cfg.client_id, "response_type": "code", "response_mode": "query",
        "redirect_uri": f"{public_url(request)}/auth/callback", "scope": "openid profile",
        "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256",
        "prompt": "select_account",
    })
    resp = RedirectResponse(f"{cfg.endpoint('authorize')}?{query}", status_code=302)
    flow = {"state": state, "nonce": nonce, "verifier": verifier, "next": target}
    _cookie(resp, request, core.FLOW_COOKIE, core.sign(flow, get_store().session_secret(), core.FLOW_SECONDS),
            core.FLOW_SECONDS, path="/auth")
    return resp


@pages.get("/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = "",
             error_description: str = "", admin_consent: str = "") -> Response:
    if admin_consent and not error:  # the client's administrator has just approved Takt for their organisation
        return _page("Takt is approved", "Takt can now be used by your organisation. Assign people a Takt role "
                     "under Enterprise applications in Microsoft Entra, then sign in.", 200, "/auth/login", "Sign in")
    cfg = core.entra()
    secret = get_store().session_secret()
    flow = core.unsign(request.cookies.get(core.FLOW_COOKIE), secret)
    if error:
        return _page("Sign-in failed", error_description.split("\n")[0][:300] or error, 400,
                     "/auth/login", "Try again")
    if not flow or not code or not hmac.compare_digest(state, flow.get("state", "")):
        return _page("Sign-in expired", "The sign-in took too long or was started in another window.", 400,
                     "/auth/login", "Sign in again")
    token = _post_token(cfg.endpoint("token"), {
        "grant_type": "authorization_code", "client_id": cfg.client_id, "client_secret": cfg.client_secret,
        "code": code, "redirect_uri": f"{public_url(request)}/auth/callback", "code_verifier": flow["verifier"],
    })
    claims = core.jwt_claims(token.get("id_token", ""))
    if not claims:
        return _page("Sign-in failed", str(token.get("error_description") or token.get("error") or
                                           "Microsoft Entra returned no identity.").split("\n")[0][:300],
                     502, "/auth/login", "Try again")
    problem = check_claims(claims, cfg, flow["nonce"])
    if problem:
        return _page("No access", problem, 403, "/auth/login", "Sign in with another account")
    canonical = {r.lower(): r for r in core.ROLES}
    roles = sorted({canonical[str(r).lower()] for r in claims.get("roles") or [] if str(r).lower() in canonical})
    session = {"sub": claims.get("oid") or claims.get("sub", ""), "tid": cfg.tenant_id, "roles": roles,
               "name": claims.get("name") or claims.get("preferred_username") or "User"}
    resp = RedirectResponse(_safe_next(flow.get("next", "/")), status_code=302)
    _cookie(resp, request, core.SESSION_COOKIE, core.sign(session, secret, core.SESSION_SECONDS),
            core.SESSION_SECONDS)
    resp.delete_cookie(core.FLOW_COOKIE, path="/auth")
    return resp


@pages.get("/logout")
def logout() -> Response:
    resp = _page("Signed out", "You have signed out of Takt.", 200, "/auth/login", "Sign in")
    resp.delete_cookie(core.SESSION_COOKIE, path="/")
    return resp


# ---- /api/auth ---------------------------------------------------------------------------

class PairRequest(BaseModel):
    code: str
    name: str = ""
    platform: str = ""


class PinRequest(BaseModel):
    pin: str


class WorkerLoginRequest(BaseModel):
    badge: str
    pin: str


@router.get("/status")
def status() -> dict:
    return {"auth": core.mode()}


@router.get("/me")
def me(request: Request) -> dict:
    ident = current(request)
    worker = _worker_lookup(ident.badge) if ident.badge else None
    return {"kind": ident.kind, "name": ident.name, "roles": sorted(ident.roles), "device_id": ident.device_id,
            "badge": ident.badge, "worker": worker["name"] if worker else ""}


@router.post("/pairings")
def create_pairing(request: Request) -> dict:
    code, expires = get_store().create_pairing(by=current(request).name)
    return {
        "code": f"{code[:4]}-{code[4:]}", "expires": expires, "minutes": PAIRING_MINUTES,
        # what the scanner app reads from the QR code: where Takt is, and the one-time code
        "uri": f"takt://pair?{urlencode({'u': public_url(request), 'c': code})}",
    }


@router.post("/devices/pair")
def pair_device(req: PairRequest) -> dict:
    now = time.time()
    while _pair_failures and _pair_failures[0] < now - 60:
        _pair_failures.popleft()
    if len(_pair_failures) >= _PAIR_FAILURES_PER_MINUTE:
        raise HTTPException(429, "Too many wrong pairing codes. Wait a minute and try again.")
    device = get_store().redeem_pairing(req.code, req.name, req.platform)
    if device is None:
        _pair_failures.append(now)
        raise HTTPException(400, "That pairing code is wrong or has expired. Ask a supervisor for a new one.")
    return {"device_id": device["id"], "name": device["name"], "token": device["token"]}


@router.get("/devices")
def devices() -> dict:
    rows = get_store().devices()
    for d in rows:
        worker = _worker_lookup(d["badge"]) if d["badge"] else None
        d["worker"] = worker["name"] if worker else ""
    return {"devices": rows, "auth": core.mode()}


@router.delete("/devices/{device_id}")
def revoke_device(device_id: str) -> dict:
    if not get_store().revoke_device(device_id):
        raise HTTPException(404, "Device not found")
    return {"revoked": device_id}


@router.get("/workers")
def worker_pins() -> dict:
    return {"pins": get_store().pin_states()}


@router.put("/workers/{badge}/pin")
def set_pin(badge: str, req: PinRequest) -> dict:
    if _worker_lookup(badge.strip()) is None:
        raise HTTPException(404, f"Unknown badge {badge!r}")
    if not core.valid_pin(req.pin):
        raise HTTPException(400, "A PIN is 4 to 8 digits")
    get_store().set_pin(badge.strip(), req.pin)
    return {"badge": badge.strip(), "has_pin": True}


@router.post("/worker/login")
def worker_login(req: WorkerLoginRequest, request: Request) -> dict:
    ident = current(request)
    if ident.kind != "device":
        raise HTTPException(400, "Badge and PIN sign-in is for paired scanners")
    badge = req.badge.strip()
    worker = _worker_lookup(badge)
    outcome = get_store().verify_pin(badge, req.pin) if worker else "wrong"
    if outcome == "locked":
        raise HTTPException(429, f"Too many wrong PINs. Try again in {PIN_LOCK_MINUTES} minutes.")
    if outcome == "no_pin":
        raise HTTPException(403, "No PIN is set for this badge. Ask a supervisor.")
    if outcome != "ok":
        raise HTTPException(401, "Wrong badge or PIN")
    return {"session": get_store().open_session(ident.device_id, badge), "worker": worker}


@router.post("/worker/logout")
def worker_logout(request: Request) -> dict:
    ident = current(request)
    if ident.kind == "device":
        get_store().close_sessions(ident.device_id)
    return {"ok": True}
