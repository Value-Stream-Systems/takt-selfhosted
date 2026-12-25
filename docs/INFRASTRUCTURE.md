# What Takt needs, and why

Everything an installation of Takt consists of, in the order you meet it. Each
part says what it is for, what it needs from you, and what would go wrong
without it. [AGENT-SETUP.md](../AGENT-SETUP.md) is the installation itself;
this page is the explanation behind it.

## At a glance

| Where | What | Created by |
|---|---|---|
| Azure, one resource group | Container registry, managed identity, container apps environment, container app, storage account with a file share, Log Analytics workspace | `scripts/install.ps1` |
| Microsoft Entra, your tenant | Two app registrations: **Takt Connector** and **Takt** | `scripts/setup-entra.ps1` |
| Business Central online | The **Takt Connector** extension, and the Takt Connector application registered with permissions | a person, in Business Central |
| The site | Browsers for the office, scanners for the warehouse, tablets or PCs at the machines | you |
| Optional | Azure OpenAI, your own domain name | you |

## People and rights

An installation needs four kinds of rights. One person can hold several.

| For | Needs |
|---|---|
| The Azure resources | **Owner** on the resource group, or Contributor plus Role Based Access Control Administrator. Contributor alone is not enough: the installer gives the application the right to pull its own image, and that is a role assignment. |
| The app registrations | An account that can create app registrations. Granting consent needs Global Administrator, Privileged Role Administrator or Cloud Application Administrator. |
| Business Central | A user with **SUPER**, to upload the extension and register the application. |
| Afterwards | Someone to give people their Takt roles, and someone at the site to sign in and say the data looks right. |

On the machine that runs the installation: PowerShell 7.2 or later, the Azure
CLI, and git. Docker, Python and Node are **not** needed there; the image is
built in Azure.

## Azure

All of it sits in one resource group, so removing Takt is removing the group.
The names below assume `"name": "takt"`.

### Container registry

Holds the Takt image. The installer builds the image in the registry itself,
from the source in this repository (`az acr build`), so nothing is pulled from
anyone else's registry and no build tools are needed on your side.

- **Size:** Basic. The image is about 140 MB; every version you install stays
  until you remove it, which is what makes going back possible.
- **Access:** no admin user, no password. Only the managed identity below may
  pull from it.

### Managed identity

What the application runs as in Azure. Its only right is to pull images from
the registry above (the *AcrPull* role, on that registry and nothing else). It
has no access to your storage, your subscription or Business Central.

### Container apps environment and container app

The environment is the place the application runs in; the container app is
Takt.

- **Size:** 1 vCPU, 2 GiB of memory. The schedule solver is what uses it.
- **Copies:** exactly one, always on. See [Limits](#limits) for why.
- **Address:** Azure gives it an HTTPS address ending in
  `azurecontainerapps.io`, with a certificate Azure issues and renews. Plain
  HTTP is refused. To use your own domain, see
  [OPERATIONS.md](OPERATIONS.md#your-own-domain).
- **Reachable from:** the internet. Sign-in is what protects it. Azure
  Container Apps can limit access to address ranges you name; these scripts
  do not set that up.
- **Settings and secrets:** the settings are environment variables on the
  container; the three secrets (Business Central client secret, sign-in client
  secret, Azure OpenAI key) are Container Apps secrets, not readable in the
  template or the logs.

### Storage account and file share

Takt's own data: a file share named `taktdata`, mounted in the container at
`/data`. It holds a handful of small files:

| File | What is in it |
|---|---|
| `takt_settings.json`, `takt_pins.json`, `takt_align_presets.json` | Planner settings, pinned jobs, saved line-up rules |
| `takt_floor.db` | What operators reported on the shop-floor kiosk |
| `takt_warehouse.db`, `takt_warehouse.json` | Waves, tasks, counts, license plates, the roster; warehouse settings |
| `takt_auth.db` | Paired scanners, worker PINs (as hashes), and the key that signs session cookies |

**Business Central data is not stored.** Takt reads it when it loads and holds
it in memory.

- **Size:** 5 GiB allowed; an installation uses a few megabytes.
- **Protection:** a deleted share can be recovered for 14 days. Snapshots are
  yours to take: [OPERATIONS.md](OPERATIONS.md#backing-up).
- **Losing it** loses pins, settings, floor history, open warehouse tasks and
  scanner pairings. Nothing in Business Central is affected, and license
  plates come back from Business Central, where Takt mirrors them.

### Log Analytics workspace

Where the container's output goes, kept 30 days. It is how you see why Takt
could not reach Business Central, or what a failed write-back said.

### What you pay for

These scripts create nothing with a fixed licence fee. The running costs are
Azure's own, and small:

- the container app, always on at 1 vCPU and 2 GiB: by far the largest part
- the Basic container registry: a fixed daily rate
- the storage account: a few megabytes
- Log Analytics: by the gigabyte of logs taken in; Takt writes little

Look the current rates up for your region in the Azure pricing calculator.
Azure OpenAI, if you use it, is billed per use on top.

## Microsoft Entra

Two app registrations, both in your own tenant, both created by
`scripts/setup-entra.ps1`. Each has a client secret that **expires** (one year
unless you ask for two). An expired secret stops Takt: put the dates in a
calendar. [OPERATIONS.md](OPERATIONS.md#a-secret-is-about-to-expire) has the
renewal.

### Takt Connector

How Takt signs in to Business Central: as an application, with no user and no
Business Central licence.

- **Permission:** *Dynamics 365 Business Central > API.ReadWrite.All*
  (application), with administrator consent. That permission only lets it
  knock; what it may read and write is decided inside Business Central, by
  the permission sets you give it there.
- **Used by:** the Takt container only.

### Takt

How your people sign in.

- **Who:** accounts of your tenant only. Your password rules, multi-factor
  authentication and conditional access apply; Takt never sees a password.
- **Roles:** Admin, Planner, Supervisor, Viewer. A person with no role cannot
  sign in at all.
- **Return address:** `https://<your Takt address>/auth/callback`, registered
  by the installer.

Without this registration Takt runs with **no sign-in**: anyone who can reach
the address can use it. That is acceptable for a first look on demo data and
for nothing else. [AUTHENTICATION.md](AUTHENTICATION.md) has the detail.

## Business Central

- **Online only.** Takt uses the Business Central online API and Entra
  application sign-in. On-premises is not supported.
- **Version:** the connector is built for application version 26.0 (2025
  release wave 1) or later.
- **Environment and company:** one environment and one company per
  installation. Install against a sandbox first.

### The Takt Connector extension

A per-tenant extension, in `dist/` ready to upload and in `al/` as source.

- **What it adds:** read-only API pages over standard tables; actions that
  run Business Central's own posting and validation when Takt writes; one
  field, **Takt Tier**, on the customer, shown on the customer card; and two
  tables of its own for license plates, with pages to look at them. It
  changes no posting routine and no other standard table or page.
- **Object numbers:** 70000 to 80000. Another extension in that range would
  collide.
- **Permission set:** **TAKT CONN**, which you give to the application.

### What you set up in Business Central

1. Upload the extension.
2. On **Microsoft Entra Applications**, register the Takt Connector
   application (its client id), enable it, and give it the permission sets
   **TAKT CONN** and **D365 BASIC**.
3. If another extension hooks into warehouse posting, the application needs
   that extension's permission set too. Business Central names the missing
   table in the error. Microsoft's E-Documents app is the common one: give
   **E-Document - Basic**. In our own sandbox posting a warehouse receipt was
   refused until the application also had **D365 BUS FULL ACCESS**.

### What Business Central itself needs to have

| For | Needs |
|---|---|
| Scheduler and Planner | Manufacturing in use: work centers with shop calendars, routings, production orders. Planning parameters on the item cards for the Planner. |
| Takt Warehouse | A location with bins. It is built for *Directed Put-away and Pick*. Warehouse employees for that location: they are the roster and the badges. The location's *Movement Worksheet* page opened once, or Business Central has no worksheet to create movements in. |

`scripts/test-bc.ps1` checks all of the above that can be checked from
outside, and says what is missing.

## The site

- **Office:** a current browser. Nothing is installed.
- **Warehouse:** scanners that can reach the Takt address over HTTPS. Either
  the Android app in `android/` (built for Honeywell mobile computers, Android
  8 or later; you build and sign it with your own key, see
  [android/README.md](../android/README.md)), or any scanner in keyboard mode
  with a browser on `/warehouse/tasks`.
- **Labels:** Takt prints from the browser or gives you a ZPL file. It does
  not send jobs to a printer itself.
- **Shop floor** (whole product): a tablet or PC with a browser per work
  center, on `/floor`.
- **Network:** everything goes out over HTTPS on port 443. Nothing connects
  in to your network, and no VPN is needed.

What Takt connects to from Azure:

| To | For |
|---|---|
| `api.businesscentral.dynamics.com` | Business Central data and write-back |
| `login.microsoftonline.com` | Tokens for Business Central; user sign-in |
| your Azure OpenAI endpoint | Only if you configure it |

## Optional: Azure OpenAI

Briefings, explanations of why an order is late, and questions in plain words.
Without it those buttons say so and everything else works.

- **Needs:** an Azure OpenAI resource with a chat model deployed (the default
  deployment name is `gpt-4o`), its endpoint and a key.
- **What is sent:** the question, and the facts Takt computed to answer it:
  order numbers, items, quantities, dates, customer names.

## Limits

- **One copy.** The schedule on the board is held in memory, and the data
  files are SQLite on a network share. A second copy would show a different
  plan and corrupt the files. The template fixes the scale at one; do not
  raise it.
- **A restart empties the board.** After an upgrade or a restart, press
  **Re-run schedule**; pins and settings are kept.
- **No failover.** If the container stops, Azure starts it again. There is
  no second copy and no second region.
- **One company, one warehouse location** at a time.
- **The shop-floor kiosk is open.** `/floor` and its API need no sign-in.
