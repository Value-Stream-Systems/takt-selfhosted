"""A stand-in for Microsoft Entra ID, for trying Takt's sign-in on a developer machine.

NOT for production: it signs anyone in, with whatever role they click.

    python tests/fake_entra.py            # listens on http://127.0.0.1:8771

Then run Takt with:
    TAKT_ENTRA_AUTHORITY=http://127.0.0.1:8771
    TAKT_ENTRA_TENANT_ID=11111111-2222-3333-4444-555555555555
    TAKT_ENTRA_CLIENT_ID=takt-local   TAKT_ENTRA_CLIENT_SECRET=anything
"""
from __future__ import annotations

import base64
import json
import secrets
import time
from urllib.parse import parse_qs, urlencode

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

BASE = "http://127.0.0.1:8771"
app = FastAPI()
_codes: dict[str, dict] = {}


@app.get("/{tenant}/oauth2/v2.0/authorize")
def authorize(request: Request, tenant: str, client_id: str, redirect_uri: str, state: str, nonce: str,
              role: str = ""):
    if not role:
        links = "".join(
            f'<p><a id="{r}" href="{request.url.path}?{urlencode({**request.query_params, "role": r})}">'
            f"Sign in as {r}</a></p>" for r in ("Admin", "Planner", "Supervisor", "Viewer", "NoRole")
        )
        return HTMLResponse(f"<body style='font:16px sans-serif;margin:10vh auto;max-width:420px'>"
                            f"<h1>Fake Entra</h1><p>Local testing only.</p>{links}")
    code = secrets.token_urlsafe(16)
    _codes[code] = {
        "aud": client_id, "iss": f"{BASE}/{tenant}/v2.0", "tid": tenant, "nonce": nonce,
        "exp": time.time() + 600, "oid": f"fake-{role.lower()}", "name": f"Test {role}",
        "roles": [] if role == "NoRole" else [role],
    }
    return RedirectResponse(f"{redirect_uri}?{urlencode({'code': code, 'state': state})}", status_code=302)


@app.post("/{tenant}/oauth2/v2.0/token")
async def token(request: Request, tenant: str):
    form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
    claims = _codes.pop(form.get("code", ""), None)
    if claims is None:
        return JSONResponse({"error": "invalid_grant", "error_description": "Unknown or used code"}, status_code=400)
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return {"id_token": f"e30.{body}.fake", "token_type": "Bearer"}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8771, log_level="warning")
