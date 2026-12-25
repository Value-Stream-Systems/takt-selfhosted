# Sign-in, roles, scanners and PINs

Who can use your Takt installation, and how.

| Who | How they sign in | What it proves |
|---|---|---|
| Planners, supervisors, viewers | Your organisation's Microsoft Entra ID | The person, and their Takt role |
| A scanner | Paired once by a supervisor; carries its own device token | The device |
| A warehouse worker on a scanner | Badge + PIN | The person using the device |
| Shop-floor kiosks (`/floor`) | Nothing | Nothing: see [Known gaps](#known-gaps) |

Sign-in is **on when the sign-in app is configured** (`signIn.clientId` in
`takt.settings.json`) and off otherwise. An installation without it is open to
anyone who can reach its address.

## How sign-in works

The **Takt** app registration is in your own tenant and accepts accounts of
your tenant only.

```mermaid
sequenceDiagram
    participant U as User's browser
    participant T as Takt
    participant E as Microsoft Entra, your tenant
    U->>T: open the Takt address
    T-->>U: redirect to your tenant's sign-in
    U->>E: sign in (your password rules, MFA, conditional access)
    E-->>U: redirect back with a one-time code
    U->>T: /auth/callback?code=…
    T->>E: exchange the code (server to server)
    E-->>T: ID token: who, which tenant, which Takt roles
    T-->>U: session cookie (12 hours)
```

Takt never sees a password. It handles sign-in itself (OpenID Connect,
authorization-code flow with PKCE) and checks the token's audience, issuer,
tenant and expiry, so it accepts users of the one tenant it is configured for
and nobody else.

## Setting it up

`scripts/setup-entra.ps1 -SignIn` creates the app registration with the four
roles and sets *Assignment required* on it, so a person without a Takt role
cannot sign in at all. `scripts/install.ps1` registers the address sign-in
returns to. `scripts/assign-role.ps1` gives people, or security groups, their
roles. [AGENT-SETUP.md](../AGENT-SETUP.md) has the order.

## Roles

| Role | Can |
|---|---|
| Viewer | See everything; ask the AI; change nothing |
| Planner | Viewer, plus run the schedule, change planning settings, write plan changes to Business Central |
| Supervisor | Viewer, plus everything in Takt Warehouse: release waves, queue work, write-back, pair scanners, set PINs |
| Admin | Everything |

A person can hold more than one role. Role changes take effect at their next
sign-in; a session lasts 12 hours.

With Takt Warehouse installed on its own there is nothing for a Planner to
do: use Supervisor, Viewer and Admin.

## Scanners and worker PINs

In Takt Warehouse, **Scanners & PINs** (Supervisor role):

- **Pair a scanner** shows a QR code and an 8-character code. Each works once
  and expires after 10 minutes. The scanner app scans the QR code; a browser
  on a scanner can type the code at `/warehouse/tasks`.
- **Revoke** stops a scanner at once. It returns to the pairing screen.
- **Set PIN** gives a worker a 4 to 8 digit PIN. Setting a new one signs them
  out. Five wrong PINs lock the badge for five minutes.

The roster starts as the warehouse employees of the location in Business
Central; someone added there later joins it at the next load.

A paired scanner can call only the handheld endpoints: the worker list, its
own worker's next task, and start / confirm / skip for that worker. It cannot
read the control tower, and it cannot act for a different worker than the one
signed in on it.

The Android app is described in [`android/README.md`](../android/README.md).
The pairing and sign-in screens are pictured in the
[Warehouse manual](WAREHOUSE_MANUAL.md#setting-up-a-scanner).

## Settings

The installer sets these on the container from `takt.settings.json`. They are
listed for whoever reads the configuration in Azure.

| Variable | Meaning |
|---|---|
| `TAKT_ENTRA_CLIENT_ID` | App id of the Takt registration. Setting it turns sign-in on. |
| `TAKT_ENTRA_CLIENT_SECRET` | Its client secret |
| `TAKT_ENTRA_TENANT_ID` | Your tenant id (GUID). Only this tenant can sign in. |
| `TAKT_PUBLIC_URL` | The address people use, for the sign-in return address and the pairing QR code |
| `TAKT_MODULES` | `all`, or `warehouse` for Takt Warehouse on its own |
| `TAKT_AUTH` | `entra` or `off` to override. `entra` without the settings above refuses everyone. Not set by the installer. |
| `TAKT_ENTRA_AUTHORITY` | Sign-in host. Default `https://login.microsoftonline.com`; another for a sovereign cloud. Not set by the installer. |
| `TAKT_SESSION_SECRET` | Key that signs session cookies. Not set: Takt generates one and keeps it in `takt_auth.db`. |

`takt_auth.db` holds devices, pairing codes, worker sessions and PINs as
hashes only.

## What is checked

- **Sign-in:** the ID token's audience is this app, its issuer and tenant are
  the configured tenant, the nonce matches this browser's sign-in, and it has
  not expired. The state value and PKCE verifier tie the code to the browser
  that started the sign-in.
- **Session cookie:** HMAC-signed, HttpOnly, Secure, SameSite=Lax. An altered
  cookie is rejected.
- **Redirects:** sign-in only ever returns to a path on the same installation.
- **Device and worker tokens:** random, stored hashed, sent in headers. A
  request that presents a device token is judged as a device and never falls
  back to a browser session.
- **Pairing codes:** one use, 10 minutes, and wrong guesses are throttled.

## Known gaps

- **Shop-floor kiosks are open.** `/floor` and `/api/floor/*` need no sign-in:
  anyone who can reach the address can see the run sequence and report
  output. This applies to the whole product only; Takt Warehouse on its own
  does not serve them. Until kiosks can be paired like scanners, limit who can
  reach the address if that matters to you.
- **Signing out** ends the Takt session, not the Microsoft session.
- **Wall displays** (`/?viewer=1`) need a signed-in browser with the Viewer
  role.
