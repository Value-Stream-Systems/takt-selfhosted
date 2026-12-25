# Installing Takt: runbook for an agent

This is the whole installation of Takt into a client's own Azure subscription,
written for an AI agent that has a terminal. An engineer can follow it by hand
just as well. Read it through once before starting.

**What you are building:** one container app running Takt, with its registry,
storage and logs, in one Azure resource group; two app registrations in the
client's Microsoft Entra tenant; and the Takt Connector extension in their
Business Central online. [docs/INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md)
explains every part.

**How long:** about an hour, most of it waiting for people. The commands
themselves take about fifteen minutes.

**Status of these scripts:** the installer has not yet been run end to end.
[README.md](README.md#what-has-been-run-and-what-has-not) lists which scripts
have run and which have not. On a first installation, a script may need a
correction: when one fails, read its message, fix the cause in the script if
that is where it lies, and say what you changed in your hand-over.

## Rules for the agent

1. **Never show a secret.** Client secrets and keys are written by the
   scripts to `takt.secrets.json` and read from there. Do not print that
   file, echo a secret, put one on a command line, or paste one into a chat.
   If a person gives you a secret, store it with the command in step 2 and
   say only that it is stored.
2. **Stop where a step says STOP.** Those steps need a person with rights you
   do not have, or a decision that is theirs. Say exactly what you need, wait,
   then run the check that follows. Do not look for a way around it.
3. **Run the check after every step and read it.** Each step ends with a
   command that proves it worked. If it fails, fix the cause; do not continue.
4. **Do not weaken the installation to make a step pass.** In particular: do
   not install for real use without sign-in, do not raise the number of
   copies above one, do not give the Takt Connector application more
   Business Central permissions than a refusal names, and do not turn
   anything public that the template does not.
5. **Install against a Business Central sandbox first** unless the person
   responsible tells you in so many words to go straight to production.
6. **Change nothing in Business Central data.** The installation only reads.
   Takt writes to Business Central when a user confirms something on screen,
   which is theirs to do, not yours.
7. **Commit nothing.** `takt.settings.json` and `takt.secrets.json` are
   ignored by git on purpose.
8. **Every script is safe to run again.** If you are unsure where a run
   stopped, run it again rather than repeating its parts by hand.

## What to find out first

Ask the person responsible for these before running anything. Do not guess.

| | Question | Goes into `takt.settings.json` |
|---|---|---|
| 1 | The whole product, or Takt Warehouse on its own? | `modules`: `all` or `warehouse` |
| 2 | Which Azure subscription, which region, and what should the resource group be called? | `subscription`, `location`, `resourceGroup` |
| 3 | A short name for the installation: lower-case letters and digits, 2 to 16. It names the resources and starts the address. | `name` |
| 4 | The site's time zone, as an IANA name (`America/Chicago`, `Europe/Berlin`) | `timeZone` |
| 5 | Business Central: tenant id, environment name, company name exactly as Business Central shows it | `businessCentral` |
| 6 | Who is the first Takt administrator (their sign-in name)? | not stored; used in step 3 |
| 7 | Azure OpenAI: do they want it, and if so the endpoint, the deployment name and a key | `azureAi`; the key as a secret |
| 8 | Their own domain name for Takt, or the address Azure gives? | leave `publicUrl` empty for now; [docs/OPERATIONS.md](docs/OPERATIONS.md#your-own-domain) adds a domain later |

And who the people are, because you will need them:

| Person | For |
|---|---|
| Azure: **Owner** of the resource group (or of the subscription, if the group does not exist yet) | Steps 1 and 5 run as them |
| Entra: someone who may create app registrations and **grant administrator consent** | Step 3 |
| Business Central: a user with **SUPER** | Step 4 |
| The site: a planner or warehouse supervisor | Step 7 |

## Step 0. This machine

Needs PowerShell 7.2 or later, the Azure CLI, and git. Not Docker, Python or
Node.

```powershell
$PSVersionTable.PSVersion      # 7.2 or later
az version                     # any current version
az containerapp --help         # if this fails: az extension add -n containerapp
git --version
```

Work from the root of this repository. All commands below are run there, in
PowerShell (`pwsh`).

## Step 1. Settings and sign-in to Azure

```powershell
Copy-Item takt.settings.example.json takt.settings.json
```

Fill in `takt.settings.json` from the answers above. Leave
`businessCentral.clientId`, `signIn.clientId` and `signIn.tenantId` empty: step
3 fills them. A filled-in file looks like this:

```json
{
  "subscription": "Contoso Production",
  "resourceGroup": "takt-rg",
  "location": "eastus",
  "name": "takt",
  "modules": "all",
  "timeZone": "America/Chicago",
  "publicUrl": "",
  "businessCentral": { "tenantId": "", "environment": "Sandbox", "company": "Contoso Manufacturing", "clientId": "" },
  "signIn": { "tenantId": "", "clientId": "" },
  "azureAi": { "endpoint": "", "deployment": "gpt-4o" }
}
```

**STOP: a person signs in.** Ask the Azure owner to run `az login` in this
terminal (add `--tenant <tenant id>` if they have several). You cannot do it
for them.

Check:

```powershell
./scripts/preflight.ps1
```

It must end with **Ready to install.** If it reports resource providers that
are not registered, run `./scripts/preflight.ps1 -Register` (it needs rights
on the subscription and takes a few minutes). If it reports missing roles,
that is for the Azure owner to grant; do not continue without them.

## Step 2. Secrets a person hands you

Only if they use Azure OpenAI. Store the key without showing it:

```powershell
$key = Read-Host 'Azure OpenAI key' -MaskInput
. ./scripts/common.ps1; Save-TaktSecret 'azureAiApiKey' $key; Remove-Variable key
```

The other two secrets are created in the next step and never pass through
your hands.

## Step 3. The two app registrations

The Azure CLI must be signed in to the tenant Business Central and the users
are in. If that is a different sign-in from step 1, **STOP** and ask the Entra
administrator to run `az login --tenant <tenant id> --allow-no-subscriptions`.

```powershell
./scripts/setup-entra.ps1 -Connector -SignIn -Admin <first administrator's sign-in name>
```

It creates **Takt Connector** and **Takt**, writes their ids into
`takt.settings.json` and their secrets into `takt.secrets.json`, gives the
first administrator the Takt Admin role, and tries to grant administrator
consent for Business Central.

Read its output:

- `Administrator consent granted`: carry on.
- `Administrator consent was NOT granted`: **STOP.** Give the link it printed
  to someone who may grant consent, and wait until they have opened it and
  accepted. Step 4's check tells you whether it worked.

If the Azure sign-in in step 1 was a different one, sign back in to it now
(`az login`, by the Azure owner).

## Step 4. Business Central

**STOP: a person with SUPER does this in Business Central.** Give them these
instructions and the client id of **Takt Connector** (`businessCentral.clientId`
in `takt.settings.json`; an id is not a secret).

1. **Upload the extension.** Search for *Extension Management*. Choose
   **Manage > Upload Extension**, select `dist/TaktConnector_<version>.app`
   from this repository, accept, **Deploy**. Under **Manage > Deployment
   Status** wait for it to say *Completed*.
2. **Register the application.** Search for *Microsoft Entra Applications*.
   **New**. Client ID: the Takt Connector id. Description: `Takt`. State:
   **Enabled**. Under *User Permission Sets* add **TAKT CONN** and
   **D365 BASIC**.
3. **For Takt Warehouse:** open the *Movement Worksheet* page once for the
   warehouse location. A location whose worksheet was never opened has none,
   and Business Central cannot create movements for it.

Check, from this machine. It reads only:

```powershell
./scripts/test-bc.ps1
```

It must end with **Business Central is ready for Takt.** What its failures
mean:

| It says | Cause | Who fixes it |
|---|---|---|
| `No token` | Wrong tenant id or client id, or the secret is wrong | You: check `takt.settings.json`; run step 3 again |
| `HTTP 401` | The application is not registered or not enabled in Business Central, or consent was not granted | The Business Central user (point 2), or the Entra administrator (step 3) |
| `HTTP 403`, or a line under *What the application can read* fails | A permission set is missing | The Business Central user: **TAKT CONN** and **D365 BASIC** |
| `HTTP 404` | The environment name is wrong, or the extension is not published there | You: the name is the one in the Business Central address; the Business Central user (point 1) |
| `No company '…'` | The company name differs from Business Central's | You: copy one of the names it lists |
| `Older than 1.0.0.22` | An older connector is published | The Business Central user (point 1), with the file in `dist/` |
| `No location has Bin Mandatory` | Takt Warehouse has nowhere to work | **STOP**: this is warehouse set-up in Business Central, not something to change during an installation. Tell the person responsible. |

## Step 5. Install

```powershell
./scripts/install.ps1
```

Allow ten to fifteen minutes: it creates the resources, builds the image in
the registry, starts Takt, registers the sign-in return address, and runs the
checks. It ends with the address.

If it stops part way, read the message, fix the cause, and run it again. It
picks up what is there.

Check (the installer already ran it; run it again whenever you want to know):

```powershell
./scripts/verify.ps1
```

It must end with **All checks passed.** The line `Sign-in is on` must be
there. If it says sign-in is OFF, `signIn.clientId` is empty: go back to
step 3.

## Step 6. People

Give each person their role. Ask the person responsible for the list; do not
decide it.

```powershell
./scripts/assign-role.ps1 -User dana@example.com -Role Supervisor
./scripts/assign-role.ps1 -Group "Production planners" -Role Planner
./scripts/assign-role.ps1 -List
```

| Role | For |
|---|---|
| Admin | Whoever looks after Takt |
| Planner | Production planners and buyers (whole product) |
| Supervisor | Warehouse supervisors |
| Viewer | Everyone who should see and not change |

## Step 7. A person looks at it

**STOP: you cannot sign in as a person.** `verify.ps1` proves the outside.
Ask the first administrator and someone from the site to do the following and
tell you what they see. The installation is not finished until they have.

The whole product:

1. Open the address. Microsoft asks them to sign in; then the schedule board
   opens.
2. Press **Re-run schedule**. Within a minute the board fills with their
   production orders, on their work centers. Do they recognise today's work?
3. Open **Planner** and press **Run plan**. Proposals appear. Approve nothing
   yet.
4. Open `/warehouse` (next point).

Takt Warehouse, on its own or as part of the whole:

1. Open the address (on its own it opens the warehouse; otherwise add
   `/warehouse`). The top bar must say their location code and **Business
   Central · live**, not *Demo warehouse*. If it says demo, a notice on the
   screen says why; run `./scripts/test-bc.ps1`.
2. Is that the right location? Takt takes the first one with *Directed
   Put-away and Pick*. To work another, they enter its code under **Setup >
   Planning settings > Location**, save, and press **Reload**.
3. **Scanners & PINs > Pair a scanner**, then pair one scanner: the app scans
   the code, or a browser on the scanner opens `<address>/warehouse/tasks` and
   types it. **Set PIN** for one worker and sign in on the scanner.

Nothing in this step writes to Business Central. The first real write (a wave
released, a receipt posted, a plan approved) is the site's decision, with
[docs/WAREHOUSE_MANUAL.md](docs/WAREHOUSE_MANUAL.md) in hand.

## Step 8. Hand over

1. **Secrets.** `takt.secrets.json` holds the client secrets in plain text.
   Have the person responsible put them in their password vault, then delete
   the file. Anyone who later runs `install.ps1 -SkipBuild` needs them again.
2. **Write down, for whoever runs Takt from now on:**
   - the address, the subscription and the resource group
   - the two secret expiry dates (one year from today unless you chose two):
     an expired secret stops Takt
   - the image tag that is running (`./scripts/upgrade.ps1 -List`)
   - where `takt.settings.json` is kept (not in git; it holds no secrets)
3. **Backups.** Nothing takes them automatically. Agree who runs
   `./scripts/backup.ps1` and how often, or set up Azure Backup for the file
   share. [docs/OPERATIONS.md](docs/OPERATIONS.md#backing-up).
4. **Scanners.** If they use the Android app, someone builds and signs it
   with a key that belongs to them: [android/README.md](android/README.md).
   Without it, scanners use the browser.
5. **Going to production,** if this was the sandbox. Make production a
   second installation: another `name` and `resourceGroup` in
   `takt.settings.json`, `businessCentral.environment` set to production, the
   Business Central user repeats step 4 there, then `./scripts/test-bc.ps1`
   and `./scripts/install.ps1`. The two app registrations serve both; the
   installer adds the second return address. Delete the sandbox installation's
   resource group when it is no longer wanted. Pointing the sandbox
   installation at production instead would carry the sandbox's waves, tasks
   and license plates into it, and we have not tried what that does.

Say plainly what was done, what a person still has to do, and anything that
did not pass.

## If something does not work

[docs/OPERATIONS.md](docs/OPERATIONS.md#when-something-is-wrong) has the
table. The three commands that answer most questions:

```powershell
./scripts/verify.ps1                                                    # is Takt up, is sign-in on
./scripts/test-bc.ps1                                                   # can it reach Business Central
az containerapp logs show -n <name> -g <resource group> --tail 100 --format text
```

To start over on an installation that never held real work, delete the
resource group (`az group delete -n <resource group>`) and run step 5 again.
The app registrations and the Business Central set-up stay as they are.
