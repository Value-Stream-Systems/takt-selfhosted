# Running Takt

What comes after the installation: new versions, backups, the secrets that
expire, changing settings, your own domain, looking at logs, and taking Takt
out again. Every script reads `takt.settings.json` and uses the Azure CLI
sign-in of whoever runs it.

## Looking at it

```powershell
./scripts/verify.ps1
```

Reads only. It says whether the application is running and healthy, whether
the address answers, whether sign-in is on, and whether the log has errors. Run
it after anything on this page.

The log itself:

```powershell
az containerapp logs show -n takt -g takt-rg --tail 100 --format text
az containerapp logs show -n takt -g takt-rg --follow --format text     # live
```

Thirty days of it are in the Log Analytics workspace (`takt-logs`), table
`ContainerAppConsoleLogs_CL`.

## A new version

You receive a new version as a new state of this repository. `VERSION` says
which version of Takt and of the Takt Connector it is.

1. Bring the repository up to date: `git pull`.
2. If `VERSION` names a newer Takt Connector than the one in Business
   Central, upload `dist/TaktConnector_*.app` there first (Extension
   Management > Manage > Upload Extension). Takt works with an older
   connector, but says on screen what it could not read. Try it in a sandbox
   environment before production.
3. Take a backup: `./scripts/backup.ps1`.
4. Build and switch:

   ```powershell
   ./scripts/upgrade.ps1
   ```

   Takt is away for about a minute. Settings and secrets are not touched.
5. Press **Re-run schedule** on the board: the schedule is held in memory and
   a restart empties it. Pins, settings and warehouse work are kept.

**Going back.** Every image you installed is still in the registry:

```powershell
./scripts/upgrade.ps1 -List              # what is there, and what is running
./scripts/upgrade.ps1 -Back 20270104-0915
```

Going back changes the program, not the data. If the newer version changed
the data files in a way the older one cannot read, restore the backup from
step 3 as well.

## Backing up

Takt's own data is a few small files on one file share
([what is in them](INFRASTRUCTURE.md#storage-account-and-file-share)).
Business Central data is not there.

```powershell
./scripts/backup.ps1                          # a snapshot, kept in the storage account
./scripts/backup.ps1 -Download D:\backups     # and a copy on this machine
./scripts/backup.ps1 -List
./scripts/backup.ps1 -Keep 30                 # new snapshot, then keep the newest 30
```

A snapshot costs only what changes after it. Nothing takes them for you: run
the script on a schedule (a daily task on a machine that is signed in to
Azure, or an Azure Automation runbook), or protect the file share with Azure
Backup.

**Restoring** needs a downloaded copy:

```powershell
./scripts/backup.ps1 -Restore D:\backups\takt-2027-01-04T06-00-00-0000000Z
```

It takes a snapshot of what is there now, stops Takt, puts the files back and
starts Takt again. Everything done in Takt since the copy was taken is lost:
tasks confirmed, pins set, scanners paired. What was already written to
Business Central stays there.

## A secret is about to expire

The two app registrations have client secrets that expire, one year after
they were made unless you chose two. When one expires:

| Secret | What stops |
|---|---|
| Takt Connector | Takt cannot reach Business Central: nothing loads, nothing is written |
| Takt (sign-in) | Nobody can sign in |

Renew before the date:

```powershell
./scripts/setup-entra.ps1 -Connector        # or -SignIn; adds a new secret beside the old one
./scripts/install.ps1 -SkipBuild            # gives it to Takt; the image stays as it is
```

The first command writes the new secret to `takt.secrets.json`; the second
needs **both** secrets to be there (or in the environment variables
`TAKT_BC_CLIENT_SECRET` and `TAKT_ENTRA_CLIENT_SECRET`), because it sends all
of them. A secret it cannot find is replaced by the word "unset" and that part
of Takt stops. Afterwards remove the old secret in Entra (App registrations >
the app > Certificates & secrets) and delete `takt.secrets.json`.

To replace one secret without the others at hand:

```powershell
az containerapp secret set -n takt -g takt-rg --secrets bc-client-secret=<the new secret>
az containerapp revision restart -n takt -g takt-rg --revision (az containerapp show -n takt -g takt-rg --query properties.latestRevisionName -o tsv)
```

The secret names are `bc-client-secret`, `entra-client-secret` and
`azure-ai-api-key`.

## Changing a setting

Edit `takt.settings.json`, then:

```powershell
./scripts/install.ps1 -SkipBuild
```

That covers the Business Central environment or company, the time zone, Azure
OpenAI, the public address, and switching between the whole product and Takt
Warehouse on its own (`"modules"`). The secrets must be at hand, as above.
Takt restarts.

Settings people change on screen (planner settings, warehouse settings,
carriers, doors) are in Takt's data, not here.

## Giving people access

```powershell
./scripts/assign-role.ps1 -User dana@example.com -Role Supervisor
./scripts/assign-role.ps1 -Group "Warehouse leads" -Role Supervisor
./scripts/assign-role.ps1 -List
```

Or in the Entra portal: Enterprise applications > Takt > Users and groups. A
role takes effect at the person's next sign-in. To take access away, remove
the assignment there; an open session lasts up to 12 hours.
[AUTHENTICATION.md](AUTHENTICATION.md) says what each role may do.

## Your own domain

Out of the box the address ends in `azurecontainerapps.io`. To use a name of
your own, such as `takt.example.com`:

1. Add the name to the container app as a custom domain with a managed
   certificate. Azure asks for two DNS records, a CNAME to the app's address
   and a TXT record that proves the domain is yours. Follow Microsoft's page
   "Custom domain names and free managed certificates in Azure Container
   Apps"; we have not scripted it.
2. Set `"publicUrl": "https://takt.example.com"` in `takt.settings.json`.
3. `./scripts/install.ps1 -SkipBuild`. Takt then sends sign-in back to the
   new address and puts it in the scanner pairing code, and the installer
   registers the new return address on the sign-in app.
4. Scanners paired before the change keep working on the old address, which
   still answers. To move one, revoke it and pair it again.

## Restarting

```powershell
az containerapp revision restart -n takt -g takt-rg --revision (az containerapp show -n takt -g takt-rg --query properties.latestRevisionName -o tsv)
```

Then press **Re-run schedule**.

## Taking Takt out

1. Take a last backup if the data matters: `./scripts/backup.ps1 -Download <folder>`.
2. Delete the resource group. Everything Azure-side is in it.

   ```powershell
   az group delete -n takt-rg
   ```

3. In Entra, delete the two app registrations, **Takt** and **Takt Connector**.
4. In Business Central, remove the application from **Microsoft Entra
   Applications**, and uninstall the **Takt Connector** extension on
   Extension Management. Uninstalling keeps the license plate tables' data
   unless you choose to delete extension data.

## When something is wrong

| What you see | Likely cause | Do |
|---|---|---|
| Takt shows demo data although Business Central is configured | Business Central could not be read; the screen carries a notice saying why | `./scripts/test-bc.ps1`: it names the step that fails |
| "Sign-in is not configured" | Sign-in is required but a setting is missing | Check `signIn` in `takt.settings.json`, then `./scripts/install.ps1 -SkipBuild` |
| Microsoft's page says the reply address does not match | The return address is not registered, or `publicUrl` is not the address people use | `./scripts/install.ps1 -SkipBuild` registers it; check `publicUrl` |
| "Your account has no Takt role", or Microsoft says the user is not assigned | The person has no role | `./scripts/assign-role.ps1` |
| Signed in, but the board is empty | No schedule has been run since the last restart | **Re-run schedule** |
| A write to Business Central is refused with a permissions message | The application lacks a permission set in Business Central | Give it the set that holds the table the message names ([INFRASTRUCTURE.md](INFRASTRUCTURE.md#what-you-set-up-in-business-central)) |
| Nothing loads from Business Central since a certain day | The Takt Connector secret expired | [A secret is about to expire](#a-secret-is-about-to-expire) |
| "database is locked" in the log | More than one copy is running, or the share was mounted differently | `./scripts/verify.ps1` checks the scale; re-run `./scripts/install.ps1 -SkipBuild` to put the template back |
| The scanner app refuses the address | Release builds of the app accept HTTPS only | Use the HTTPS address |
