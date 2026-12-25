# Takt, installed in your own Azure subscription

This repository is everything needed to run Takt yourself: the source code, the
Business Central extension, the scanner app, and the scripts and template that
put it into an Azure subscription you own. Nothing in it depends on the
vendor's systems once you have it.

Takt works on top of **Microsoft Dynamics 365 Business Central online**.
Business Central stays the system of record; Takt reads it live, plans on it,
and writes back only what a person confirms on screen.

## Two ways to install it

| | The whole product | Takt Warehouse on its own |
|---|---|---|
| Setting | `"modules": "all"` | `"modules": "warehouse"` |
| What people get | Scheduler, Planner, shop-floor kiosk, and Takt Warehouse | Takt Warehouse: the control tower and the handheld task app |
| Opens on | the schedule board | the warehouse control tower |
| Business Central needs | manufacturing (production orders, routings, work centers) and, for the warehouse, a location with bins | a location with bins |
| Takt roles in use | Admin, Planner, Supervisor, Viewer | Admin, Supervisor, Viewer |

It is the same software either way. Warehouse on its own switches the other
parts off: their pages and their API answer 404. Changing your mind later is
one setting and a re-run of the installer.

## What gets installed

```mermaid
flowchart LR
    subgraph you["Your Azure subscription: one resource group"]
        reg["Container registry<br/>the Takt image, built from this repository"]
        app["Container app<br/>Takt: 1 vCPU, 2 GiB, one copy<br/>HTTPS address"]
        files["File share<br/>Takt's own data"]
        logs["Log Analytics<br/>30 days of logs"]
        reg --> app
        app --- files
        app --> logs
    end
    subgraph entra["Your Microsoft Entra tenant"]
        signin["App registration: Takt<br/>who may sign in, with which role"]
        conn["App registration: Takt Connector<br/>how Takt reaches Business Central"]
    end
    bc["Business Central online<br/>with the Takt Connector extension"]
    people["Planners, supervisors<br/>in a browser"] -->|HTTPS| app
    scanners["Scanners<br/>Android app or browser"] -->|HTTPS| app
    app -->|sign-in| signin
    app -->|"API, as Takt Connector"| bc
    conn -.-> bc
    ai["Azure OpenAI<br/>optional"]
    app -.-> ai
```

Six Azure resources, two app registrations, one Business Central extension.
[docs/INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md) explains each one, what it is
for, what it costs you to run, and what Takt does not need.

## Installing

**[AGENT-SETUP.md](AGENT-SETUP.md)** is the installation, start to finish. It
is written so that an AI agent with a terminal can carry it out, stopping
where a person has to act, and it reads just as well for an engineer doing it
by hand.

The short version, for someone who has done it before:

```powershell
Copy-Item takt.settings.example.json takt.settings.json   # then fill it in
./scripts/preflight.ps1                                    # can this machine and sign-in do it?
./scripts/setup-entra.ps1 -Connector -SignIn -Admin you@example.com
#   in Business Central: upload dist/TaktConnector_*.app, register the application
./scripts/test-bc.ps1                                      # is Business Central ready?
./scripts/install.ps1                                      # ten to fifteen minutes
```

## What is in this repository

| Path | What |
|---|---|
| [AGENT-SETUP.md](AGENT-SETUP.md) | The installation runbook |
| [docs/INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md) | Everything Takt needs, and why |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | New versions, backups, expiring secrets, your own domain, removing it |
| [docs/AUTHENTICATION.md](docs/AUTHENTICATION.md) | Sign-in, roles, scanners and PINs |
| [docs/WAREHOUSE_MANUAL.md](docs/WAREHOUSE_MANUAL.md) | Takt Warehouse, for supervisors and workers |
| [docs/WORKCENTER_PLANNING_MANUAL.md](docs/WORKCENTER_PLANNING_MANUAL.md) | Planning around a work center |
| [docs/FLOOR_MANUAL.md](docs/FLOOR_MANUAL.md) | The shop-floor kiosk |
| `infra/main.bicep` | The Azure template |
| `scripts/` | Install, check, upgrade, back up, assign roles |
| `dist/` | The Takt Connector extension, built, ready to upload to Business Central |
| `src/`, `frontend/` | Takt itself: Python service and React screens |
| `al/` | Source of the Takt Connector extension, with its API reference in [al/README.md](al/README.md) |
| `android/` | Source of the scanner app ([android/README.md](android/README.md)) |
| `tests/` | The test suite (`pytest`) |
| `VERSION` | Which version of Takt and of the connector this is |

## Before you start

- **Business Central online.** On-premises Business Central is not supported.
- **One company, one site per installation.** Takt connects to one Business
  Central company. Takt Warehouse works one location at a time.
- **Takt runs as exactly one copy.** There is no second copy to fail over to;
  a restart takes about a minute. [docs/INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md#limits)
  has the reasons.
- **The shop-floor kiosk has no sign-in** (whole product only). Anyone who can
  reach the address can open `/floor`. See
  [docs/AUTHENTICATION.md](docs/AUTHENTICATION.md#known-gaps).

## What has been run, and what has not

This edition is new. The software in it is the same Takt that runs hosted;
the way it is installed here is not yet proven end to end.

| | Status |
|---|---|
| Takt itself | The product the vendor runs hosted, plus two things that are new here: the Warehouse-only setting and choosing the warehouse location on screen. Its test suite passes from this repository (264 tests). |
| Takt Warehouse on its own (`modules: warehouse`) | Run locally and checked in a browser: opens on the warehouse, no scheduler link, the other parts answer 404. Covered by a test. Not yet run by a client. |
| `scripts/test-bc.ps1` | Run against a real Business Central sandbox: the success path, a wrong environment name and a wrong secret. |
| `scripts/preflight.ps1` | Run against a real subscription. Changes nothing. |
| `scripts/verify.ps1`, `upgrade.ps1 -List`, `assign-role.ps1 -List` | Run, read-only, against a hosted Takt instance, which is the same container behind the same sign-in. |
| `infra/main.bicep` | Compiles without warnings. **Never deployed.** It differs from the template the hosted product uses in two ways that matter: the image is pulled with a managed identity instead of a registry password, and it is deployed in two passes. |
| `scripts/install.ps1`, `setup-entra.ps1`, `assign-role.ps1` (assigning), `upgrade.ps1` (building and switching), `backup.ps1` | **Never run.** They parse. Nobody has watched them work. |
| Uploading the extension through Extension Management | Not done by us: we publish from the development tools. It is Business Central's standard way to install a per-tenant extension. |
| A custom domain | Not scripted and not tried in this edition. |

The first installation is therefore also the test. Do it against a Business
Central sandbox, in a resource group that can be deleted.

## Running it on a laptop, to look

No Azure and no Business Central needed; Takt opens on its demo data.

```powershell
python -m venv .venv
.venv/Scripts/Activate.ps1          # Linux and macOS: source .venv/bin/activate
pip install -r requirements.txt
cd frontend; npm install; npm run build; cd ..
uvicorn takt.api.app:app --app-dir src
```

Open http://localhost:8000, and http://localhost:8000/warehouse. Set
`TAKT_MODULES=warehouse` first to see Takt Warehouse on its own.
