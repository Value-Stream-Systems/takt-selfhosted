"""Authentication: Entra sign-in, roles, scanner pairing and worker PINs."""
from __future__ import annotations

import base64
import json
import time
from datetime import datetime
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from takt.api.app import app
from takt.auth import core
from takt.auth import web as auth_web
from takt.auth.store import AuthStore
from takt.warehouse import service
from takt.warehouse.store import WarehouseStore

TENANT = "11111111-2222-3333-4444-555555555555"
CLIENT_ID = "takt-app-id"
ISSUER = f"https://login.microsoftonline.com/{TENANT}/v2.0"


@pytest.fixture()
def hosted(monkeypatch, tmp_path):
    """Takt configured as a hosted instance for one client tenant."""
    for key, value in {
        "TAKT_ENTRA_CLIENT_ID": CLIENT_ID, "TAKT_ENTRA_CLIENT_SECRET": "s3cret",
        "TAKT_ENTRA_TENANT_ID": TENANT, "TAKT_PUBLIC_URL": "https://takt.test",
        "TAKT_WAREHOUSE_SETTINGS": str(tmp_path / "wh.json"),
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("TAKT_AUTH", raising=False)
    auth_store = AuthStore(tmp_path / "auth.db")
    auth_web.configure(store=auth_store)
    service.configure(store=WarehouseStore(tmp_path / "wh.db"))
    service.load("demo", as_of=datetime.now().replace(hour=8, minute=30, second=0, microsecond=0))
    yield auth_store
    auth_web.configure(store=None)
    service.configure(store=None)


def browser() -> TestClient:
    return TestClient(app, base_url="https://takt.test", follow_redirects=False)


def id_token(**claims) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"header.{body}.signature"


def sign_in(client: TestClient, monkeypatch, roles=("Supervisor",), **override):
    """Walk the sign-in: /auth/login -> (Entra) -> /auth/callback. Returns the callback response."""
    start = client.get("/auth/login?next=/warehouse")
    assert start.status_code == 302
    sent = {k: v[0] for k, v in parse_qs(urlparse(start.headers["location"]).query).items()}
    claims = {"aud": CLIENT_ID, "iss": ISSUER, "tid": TENANT, "nonce": sent["nonce"], "exp": time.time() + 600,
              "oid": "user-1", "name": "Dana Whitfield", "roles": list(roles), **override}
    posted = {}

    def fake_token(url, form):
        posted.update(form, url=url)
        return {"id_token": id_token(**claims)}

    monkeypatch.setattr(auth_web, "_post_token", fake_token)
    done = client.get(f"/auth/callback?code=abc&state={override.get('_state', sent['state'])}")
    done.sent, done.posted = sent, posted
    return done


# ---- off by default -----------------------------------------------------------------------

def test_authentication_is_off_until_entra_is_configured(monkeypatch, tmp_path):
    monkeypatch.delenv("TAKT_ENTRA_CLIENT_ID", raising=False)
    monkeypatch.delenv("TAKT_AUTH", raising=False)
    monkeypatch.setenv("TAKT_WAREHOUSE_SETTINGS", str(tmp_path / "wh.json"))
    auth_web.configure(store=AuthStore(tmp_path / "auth.db"))
    service.configure(store=WarehouseStore(tmp_path / "wh.db"))
    try:
        c = browser()
        assert c.get("/api/auth/status").json() == {"auth": "off"}
        # a brand-new instance: the handheld's sign-in screen is the first thing to ask for workers
        assert len(c.get("/api/warehouse/workers").json()) == 5
        assert c.get("/api/warehouse/status").status_code == 200
        assert c.get("/api/auth/me").json()["kind"] == "open"
        monkeypatch.setenv("TAKT_AUTH", "entra")  # required, but not configured: closed, and says why
        assert c.get("/api/warehouse/status").status_code == 401
        assert c.get("/auth/login").status_code == 503
    finally:
        auth_web.configure(store=None)
        service.configure(store=None)


def test_takt_warehouse_on_its_own_serves_the_warehouse_and_nothing_else(monkeypatch, tmp_path):
    from takt import config

    monkeypatch.delenv("TAKT_ENTRA_CLIENT_ID", raising=False)
    monkeypatch.delenv("TAKT_AUTH", raising=False)
    monkeypatch.delenv("TAKT_MODULES", raising=False)
    monkeypatch.setenv("TAKT_WAREHOUSE_SETTINGS", str(tmp_path / "wh.json"))
    auth_web.configure(store=AuthStore(tmp_path / "auth.db"))
    service.configure(store=WarehouseStore(tmp_path / "wh.db"))
    try:
        c = browser()
        assert c.get("/api/warehouse/status").json()["standalone"] is False
        assert c.get("/api/ai/status").status_code == 200  # unset: the scheduler side is there as ever
        monkeypatch.setenv("TAKT_MODULES", "warehouse")
        home = c.get("/")
        assert (home.status_code, home.headers["location"]) == (302, "/warehouse")
        assert c.get("/api/warehouse/status").json()["standalone"] is True
        assert c.get("/api/auth/status").status_code == 200  # sign-in and scanner pairing stay
        for path in ("/api/ai/status", "/api/planner/proposals", "/api/floor/workcenters", "/floor", "/docs"):
            gone = c.get(path)
            assert (gone.status_code, gone.json()["detail"]) == (404, "This installation is Takt Warehouse only"), path
        assert c.post("/api/schedule/run").status_code == 404
        monkeypatch.setenv("TAKT_MODULES", "wharehouse")  # a typo must not quietly serve everything
        with pytest.raises(ValueError):
            config.modules()
    finally:
        auth_web.configure(store=None)
        service.configure(store=None)


# ---- Entra sign-in ---------------------------------------------------------------------------

def test_signed_out_pages_go_to_sign_in_and_api_calls_are_refused(hosted):
    c = browser()
    page = c.get("/warehouse?x=1#y")
    assert (page.status_code, page.headers["location"]) == (302, "/auth/login?next=%2Fwarehouse%3Fx%3D1")
    assert c.get("/api/warehouse/overview").status_code == 401
    assert c.post("/api/schedule/run").status_code == 401
    assert c.get("/api/auth/status").json() == {"auth": "entra"}  # public: tells the page what to do
    assert c.get("/api/floor/employees").status_code == 200  # shop-floor kiosks stay open for now


def test_sign_in_goes_to_the_clients_tenant_and_sets_a_session(hosted, monkeypatch):
    c = browser()
    done = sign_in(c, monkeypatch, roles=("supervisor", "SomethingElse"))
    start = done.sent
    assert (start["client_id"], start["redirect_uri"], start["code_challenge_method"]) == (
        CLIENT_ID, "https://takt.test/auth/callback", "S256")
    assert done.posted["url"] == f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
    assert done.posted["code_verifier"] and done.posted["client_secret"] == "s3cret"
    assert (done.status_code, done.headers["location"]) == (302, "/warehouse")
    cookie = done.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "samesite=lax" in cookie.lower()
    me = c.get("/api/auth/me").json()
    assert (me["kind"], me["name"], me["roles"]) == ("user", "Dana Whitfield", ["Supervisor"])
    assert c.get("/api/warehouse/overview").status_code == 200
    assert c.get("/auth/logout").status_code == 200
    assert c.get("/api/warehouse/overview").status_code == 401
    approved = browser().get(f"/auth/callback?admin_consent=True&tenant={TENANT}")  # the admin-consent landing
    assert approved.status_code == 200 and "approved" in approved.text and "set-cookie" not in approved.headers


@pytest.mark.parametrize("override, status", [
    ({"tid": "99999999-0000-0000-0000-000000000000"}, 403),  # user of another organisation
    ({"iss": "https://login.microsoftonline.com/99999999-0000-0000-0000-000000000000/v2.0"}, 403),
    ({"aud": "some-other-app"}, 403),
    ({"nonce": "replayed"}, 403),
    ({"exp": 1}, 403),
    ({"_state": "forged"}, 400),
])
def test_sign_in_is_refused_unless_the_token_is_for_this_app_tenant_and_browser(hosted, monkeypatch, override, status):
    c = browser()
    done = sign_in(c, monkeypatch, **override)
    assert done.status_code == status
    assert core.SESSION_COOKIE not in done.headers.get("set-cookie", "")
    assert c.get("/api/warehouse/overview").status_code == 401


def test_session_cookie_cannot_be_altered_and_login_never_redirects_off_site(hosted, monkeypatch):
    c = browser()
    sign_in(c, monkeypatch, roles=("Viewer",))
    body, _, mac = c.cookies[core.SESSION_COOKIE].rpartition(".")
    forged = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    forged["roles"] = ["Admin"]
    c.cookies.set(core.SESSION_COOKIE,
                  base64.urlsafe_b64encode(json.dumps(forged).encode()).rstrip(b"=").decode() + "." + mac,
                  domain="takt.test")
    assert c.get("/api/warehouse/overview").status_code == 401

    c2 = browser()
    sent = parse_qs(urlparse(c2.get("/auth/login?next=//evil.example/x").headers["location"]).query)
    monkeypatch.setattr(auth_web, "_post_token", lambda url, form: {"id_token": id_token(
        aud=CLIENT_ID, iss=ISSUER, tid=TENANT, nonce=sent["nonce"][0], exp=time.time() + 600, roles=["Viewer"])})
    assert c2.get(f"/auth/callback?code=x&state={sent['state'][0]}").headers["location"] == "/"


def test_roles_decide_what_a_signed_in_user_may_change(hosted, monkeypatch):
    wave = service.waves_view(service.ctx())["waves"][0]["id"]
    release = f"/api/warehouse/waves/{wave}/release"

    viewer = browser()
    sign_in(viewer, monkeypatch, roles=("Viewer",))
    assert viewer.get("/api/warehouse/waves").status_code == 200
    assert viewer.post(release, json={}).status_code == 403
    assert viewer.post("/api/auth/pairings").status_code == 403
    assert viewer.post("/api/warehouse/ai/ask", json={}).status_code == 200  # asking is reading

    planner = browser()
    sign_in(planner, monkeypatch, roles=("Planner",))
    assert planner.post(release, json={}).status_code == 403
    assert planner.put("/api/settings/workcenters", json={"work_centers": []}).status_code == 200

    supervisor = browser()
    sign_in(supervisor, monkeypatch, roles=("Supervisor",))
    assert supervisor.put("/api/settings/workcenters", json={"work_centers": []}).status_code == 403
    assert supervisor.post(release, json={}).status_code == 200

    admin = browser()
    sign_in(admin, monkeypatch, roles=("Admin",))
    assert admin.put("/api/settings/workcenters", json={"work_centers": []}).status_code == 200
    assert admin.post("/api/auth/pairings").status_code == 200

    nobody = browser()  # in the tenant, but never given a Takt role
    sign_in(nobody, monkeypatch, roles=())
    assert nobody.get("/api/warehouse/waves").status_code == 403
    assert "no Takt role" in nobody.get("/warehouse").text


# ---- scanners -----------------------------------------------------------------------------------

def paired_scanner(monkeypatch) -> tuple[TestClient, TestClient, dict]:
    supervisor = browser()
    sign_in(supervisor, monkeypatch)
    pairing = supervisor.post("/api/auth/pairings").json()
    scanner = browser()
    device = scanner.post("/api/auth/devices/pair",
                          json={"code": pairing["code"], "name": "CT45 #1", "platform": "Honeywell"}).json()
    scanner.headers[core.DEVICE_HEADER] = device["token"]
    return supervisor, scanner, {**device, "pairing": pairing}


def test_pairing_code_works_once_and_the_device_is_limited_to_handheld_calls(hosted, monkeypatch):
    supervisor, scanner, device = paired_scanner(monkeypatch)
    pairing = device["pairing"]
    assert pairing["uri"].startswith("takt://pair?u=https%3A%2F%2Ftakt.test&c=") and len(pairing["code"]) == 9
    again = browser().post("/api/auth/devices/pair", json={"code": pairing["code"], "name": "second"})
    assert again.status_code == 400  # one code, one device

    assert scanner.get("/api/auth/me").json()["kind"] == "device"
    assert scanner.get("/api/warehouse/workers").status_code == 200  # names for the sign-in screen
    assert scanner.get("/api/warehouse/overview").status_code == 403
    assert scanner.get("/api/warehouse/tasks?state=all").status_code == 403
    assert scanner.post("/api/warehouse/tasks/post", json={}).status_code == 403
    assert scanner.post("/api/auth/pairings").status_code == 403
    assert scanner.get("/api/warehouse/tasks/next?badge=2002").status_code == 401  # no worker signed in yet

    listed = supervisor.get("/api/auth/devices").json()["devices"]
    assert [(d["name"], d["platform"], d["created_by"]) for d in listed] == [("CT45 #1", "Honeywell", "Dana Whitfield")]
    assert "token" not in listed[0] and device["token"] not in hosted.db_path.read_bytes().decode("latin-1")

    assert supervisor.delete(f"/api/auth/devices/{device['device_id']}").status_code == 200
    assert scanner.get("/api/warehouse/workers").status_code == 401  # a revoked scanner is locked out at once
    scanner.cookies.update(supervisor.cookies)  # and a stolen office cookie does not rescue it
    assert scanner.get("/api/warehouse/workers").status_code == 401


def test_worker_signs_in_with_badge_and_pin_and_can_only_act_as_themselves(hosted, monkeypatch):
    supervisor, scanner, _ = paired_scanner(monkeypatch)
    login = lambda badge, pin: scanner.post("/api/auth/worker/login", json={"badge": badge, "pin": pin})
    assert login("2002", "4321").status_code == 403  # no PIN set yet
    assert supervisor.put("/api/auth/workers/2002/pin", json={"pin": "12"}).status_code == 400
    assert supervisor.put("/api/auth/workers/9999/pin", json={"pin": "4321"}).status_code == 404
    assert supervisor.put("/api/auth/workers/2002/pin", json={"pin": "4321"}).status_code == 200
    assert login("2002", "0000").status_code == 401
    assert login("9999", "4321").status_code == 401  # unknown badge reads the same as a wrong PIN

    ok = login("2002", "4321")
    assert ok.status_code == 200 and ok.json()["worker"]["name"] == "Marcus Lee"
    scanner.headers[core.WORKER_HEADER] = ok.json()["session"]
    assert scanner.get("/api/auth/me").json()["worker"] == "Marcus Lee"

    supervisor.post("/api/warehouse/replenishment/tasks", json={})
    mine = scanner.get("/api/warehouse/tasks/next?badge=2002")
    assert mine.status_code == 200 and mine.json()["task"] is not None
    task = mine.json()["task"]
    assert scanner.get("/api/warehouse/tasks/next?badge=2003").status_code == 403
    assert scanner.get("/api/warehouse/workers/2003").status_code == 403
    as_other = scanner.post(f"/api/warehouse/tasks/{task['id']}/confirm", json={"badge": "2003", "qty": task["qty"]})
    assert as_other.status_code == 403
    done = scanner.post(f"/api/warehouse/tasks/{task['id']}/confirm",
                        json={"badge": "2002", "qty": task["qty"], "bin": task["from_bin"]})
    assert done.status_code == 200 and done.json()["badge"] == "2002"

    assert supervisor.get("/api/auth/devices").json()["devices"][0]["worker"] == "Marcus Lee"
    supervisor.put("/api/auth/workers/2002/pin", json={"pin": "9876"})  # a PIN reset signs the worker out
    assert scanner.get("/api/warehouse/tasks/next?badge=2002").status_code == 401


def test_wrong_pins_lock_the_badge_and_wrong_pairing_codes_are_throttled(hosted, monkeypatch):
    supervisor, scanner, _ = paired_scanner(monkeypatch)
    supervisor.put("/api/auth/workers/2003/pin", json={"pin": "2468"})
    tries = [scanner.post("/api/auth/worker/login", json={"badge": "2003", "pin": "0000"}).status_code
             for _ in range(5)]
    assert tries == [401, 401, 401, 401, 429]
    locked = scanner.post("/api/auth/worker/login", json={"badge": "2003", "pin": "2468"})
    assert locked.status_code == 429  # even the right PIN waits out the lock
    assert supervisor.get("/api/auth/workers").json()["pins"]["2003"] == {"has_pin": True, "locked": True}

    stranger = browser()
    codes = [stranger.post("/api/auth/devices/pair", json={"code": f"WRONG{n:03d}"}).status_code for n in range(11)]
    assert codes == [400] * 10 + [429]
    fresh = supervisor.post("/api/auth/pairings").json()["code"]
    assert stranger.post("/api/auth/devices/pair", json={"code": fresh}).status_code == 429  # still throttled
