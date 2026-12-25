# Takt Floor — Shop-Floor User Manual

**Takt Floor** is the shop-floor companion to the Takt scheduler. It puts the
solver's run sequence on a screen at each work center and lets operators report
what actually happened — clock in/out, start and stop jobs, record good and
scrap quantities, and log downtime — with big, touch-first controls that work
on a tablet, kiosk PC, or phone.

> Phase 1 is **capture and visibility only**. Nothing Takt Floor records is
> written back to NAV — it lives in Takt's own database, so operators can keep
> working even when NAV is busy or down.

---

## 1. Opening the kiosk

Browse to **`/floor`** on your Takt server, e.g.:

```
https://<your-takt-deployment>/floor
```

The kiosk remembers who you are and which work center it belongs to, so after
the first-time setup below it opens straight to the dispatch list.

The top bar is always visible:

| Control | What it does |
|---|---|
| **Work center chip** (amber) | Shows this kiosk's work center. Tap to change it. |
| **Supervisor / Dispatch** | Toggles between the operator dispatch list and the supervisor day view. |
| **Name chip** | Who is using the kiosk. Tap to switch operators or add a badge. |
| **Clock in / Clock out** | Time clock for the selected badge (green outline = clocked in). |

## 2. First-time setup

### Pick your badge

On first launch the kiosk asks **"Who are you?"**. Tap your tile — or register
yourself with the **Badge # / Name** form at the bottom and tap **Add**.

![Badge selection](images/floor-02-badge.png)

### Pick the work center

Tap the amber work-center chip and choose the machine or cell this kiosk
stands at. Each tile shows how many operations are queued there and how many
jobs are running right now. The choice is remembered per device.

![Work center picker](images/floor-03-workcenters.png)

## 3. The dispatch list

The main screen is the **run sequence for your work center, in the order the
Takt solver scheduled it** — position 1 is what the plan wants you to run
first. This is the same schedule the planners see on the Gantt board.

![Dispatch list](images/floor-01-dispatch.png)

Each card shows:

| Field | Meaning |
|---|---|
| **#** | Run position in the solver's sequence. |
| **Order · Item** | Production order and the item it makes. |
| **Status** | `pending` → `running` → `done` (or `paused` if it was started and stopped without being finished). |
| **Qty** | Remaining order quantity. |
| **Plan** | Scheduled start → end from the latest solve. |
| **Std** | Standard minutes for the operation (setup + run). |
| **Done / scrap** | Quantities reported so far. |
| **Running:** | Badge(s) currently working the job. |

The list refreshes automatically every 20 seconds, and it re-orders itself
whenever the planner runs a new schedule — so the floor always works to the
current plan, not yesterday's printout.

## 4. Clocking in and out

Tap **Clock in** when you arrive and **Clock out** when you leave. The button
shows your current state (green outline = clocked in). The kiosk blocks
double punches — you can't clock in twice in a row.

## 5. Running a job

1. **Tap Start** on the job you're about to run. The card turns green,
   status changes to `running`, and a banner pins your active job to the top
   of the screen — it follows you even if the list scrolls or re-sorts.

![Job running](images/floor-04-running.png)

2. You can only have **one job open at a time**. Finish (or stop) the current
   one before starting the next — the kiosk will remind you if you forget.

3. **Tap Stop** (on the card or the banner) when you finish or pause. The
   report panel opens:

![Stop and report](images/floor-05-report.png)

   - **Good qty** — pieces that passed.
   - **Scrap qty** — pieces lost. Entering scrap reveals the **reason chips**
     (Setup scrap, Material defect, Machine fault, Operator error, Tooling,
     Other) — a reason is required before you can submit.
   - **Operation complete** — tick it when the operation is finished; leave it
     unticked if you're pausing and someone will resume later (status shows
     `paused` instead of `done`).
   - **Stop & report** saves everything with your badge and the elapsed time.

## 6. Reporting downtime

Tap **⚠ Report downtime** at the bottom of the dispatch list when the work
center is stopped. Pick a reason chip, enter the minutes, and log it.

![Downtime](images/floor-06-downtime.png)

Downtime is tied to the work center (and your badge if one is selected), and
shows up immediately in the supervisor view.

## 7. Supervisor view

Tap **Supervisor** in the top bar for the day's rollup across the whole floor:

![Supervisor view](images/floor-07-supervisor.png)

- **KPI chips** — jobs today, running now, labor hours, good pieces, scrap,
  and downtime minutes.
- **Actual vs standard** — every completed operation compared against its
  routing standard; Δ is actual minus standard minutes (green = faster,
  red = slower). Over time this is the evidence base for fixing bad standards.
- **Jobs** — every job today: who ran it, when, how long, and what it produced.
- **Downtime** — the day's downtime log by work center and reason.

The view refreshes every 30 seconds — it works well on a wall TV.

## 8. How Takt Floor fits the planner

```mermaid
flowchart LR
  NAV[NAV 2018] -->|hourly sync| TAKT[Takt solver]
  TAKT -->|run sequence| FLOOR[Takt Floor kiosks]
  FLOOR -->|good / scrap / times / downtime| DB[(Floor capture DB)]
  DB -->|actual vs standard| TAKT
```

- The **dispatch list is the schedule** — the same CP-SAT solve that drives
  the planner's Gantt board, filtered to one work center and kept in solver
  order. When the planner re-runs the schedule (or the hourly auto-solve
  fires), every kiosk re-sorts within 20 seconds.
- **Capture is local-first.** Clock punches, job times, quantities, and
  downtime are stored in Takt's own database the moment you tap — no NAV
  round-trip, no waiting, nothing lost if NAV is offline.
- **Coming in later phases:** posting output and consumption back to NAV,
  downtime and OEE analytics, and feeding actual run times into Takt's
  standards-accuracy checks automatically.

## 9. Tips & troubleshooting

| Symptom | Explanation / fix |
|---|---|
| "No schedule yet" | The planner hasn't run a solve since the server restarted. Ask a planner to run the schedule (or wait for the hourly auto-solve). |
| "Already clocked in/out" | The time clock only accepts alternating punches. Check the button state in the top bar. |
| "Badge … already has an open job" | Stop your current job before starting another. The green banner at the top shows which job is open. |
| Scrap won't submit | A scrap reason chip is required whenever scrap qty > 0. |
| Wrong work center on this kiosk | Tap the amber chip in the top bar and re-pick. The choice is saved per device. |
| Job list looks different than 5 minutes ago | A new solve re-sequenced the plan — the floor always shows the latest schedule. |
| Need a new operator badge | Tap the name chip → fill Badge # and Name → **Add**. No IT involvement needed. |

---

*Takt Floor · Phase 1 · generated 2026-10-26*
