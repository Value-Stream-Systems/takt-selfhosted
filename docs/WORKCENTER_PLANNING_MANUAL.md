# Takt: Planning Around a Work Center

**Plan around a work center** is how a planner tells Takt *"this is the order
I want these jobs run on this machine"* and lets Takt re-plan the rest of the
plant around that decision.

It fits the way most plants are really run: pick the constraint (a press, a
molding machine, packaging), line up its work deliberately, then make
everything that feeds it arrive on time and everything downstream follow.

---

## 1. The idea in one picture

<div class="mermaid">
flowchart LR
    A["1 · Focus<br/>open one or more<br/>work centers"] --> B["2 · Line up<br/>drag cards, or<br/>Auto-align by rules"]
    B --> C["3 · Preview<br/>late ops, setups,<br/>idle and changeover hours"]
    C --> D["4 · Pin<br/>📌 by time or<br/>🔗 by sequence"]
    D --> E["5 · Plan around pins<br/>whole plant re-solved"]
    E --> F["6 · Review<br/>honored pins,<br/>conflicts + reasons"]
    F -->|adjust| B
</div>

The solver still plans **every** work center with finite capacity. Pins
just tell it which decisions are yours and must be kept if at all possible.

---

## 2. Opening work-center focus

There are two ways in:

- Click **Work centers** in the top bar of the main board.
- Click a **work center name** in the left column of the main board. Focus
  opens with that work center already loaded.

![Work centers button on the main board](images/wc-01-entry.png)

Use **+ Add work center…** to load more. The list is sorted busiest first and
shows, for each work center, total hours of work, number of operations, how
many are late, and how many are already pinned. Load two or three related
centers together (a molding machine and the trimming it feeds) to plan them
side by side.

Each loaded work center appears as a pill in the header. **Click a pill** to
make it the *active* work center in the planner panel (amber outline). Click
**✕** on a pill to remove it from view; its pins are not affected.

![Two work centers stacked, planner panel on the right](images/wc-03-two-centers.png)

The view opens zoomed so that a typical job on the work centers you picked is
wide enough to read. Use **Zoom in** / **Zoom out**, or Ctrl + scroll, to
change it; drag the background to move through time.

### Machine lanes

Each work center is split into **one lane per machine** so you can see what
runs side by side. What a lane means depends on how the work center is set up.

**Work centers scheduled machine by machine.** Where a work center has a
changeover rule (Settings, for example color changeovers on a molding
center), Takt's solver assigns every operation to a specific machine center
from Business Central.

- The lanes **are those machines**, named as in BC (`MOLD 2`, `ROTO 1 ARM 3A`).
- The label under the work center name reads `4 machines · color changeovers`.
- A gap between two cards on a lane is the changeover the solver left between
  them.
- A card can only sit on a machine its tooling fits (see *Drag*, below).

**All other work centers.** Business Central records which work center runs
an operation, not which machine, so **Takt assigns the lane** for display.

- An operation keeps its lane from one solve to the next whenever it can, so
  the picture doesn't reshuffle.
- The label shows the capacity, for example
  `3 mach. · calendar ≈ 2 in parallel`. That means BC lists three machines,
  but the work-center calendar only provides enough hours for about two to run
  at once. Takt plans with the calendar figure, and shows that many lanes.
- Work centers marked as unlimited capacity show `unlimited capacity` and
  lanes are only for readability.

---

## 3. Reading a card

Every operation is a card with the details you would otherwise hover for.

![An order card](images/wc-04-card.png)

| Part of the card | Meaning |
|---|---|
| **Order number** (first line, bold) | BC production order. A prefix shows its pin state (see below). |
| **Color chip** | Resin or material color read from the item number, with a swatch. Only on work centers with color changeovers. |
| **Status chip** | `Released` (green), `Firm Planned` (blue) or `Planned` (amber). |
| **Tier chip** | Best customer tier among the sales orders this order serves: X, A, B, C or D. |
| **Material chip** | `Material ✓` covered · `Waiting on PO` a purchase order must arrive first · `Short` nothing on hand or on order. |
| **% chip** | Output already reported against the order. |
| Second line | Item number · operation. |
| Third line | Customer, or *No customer (stock)*. |
| Fourth line | Due date (red with **LATE** if the current plan misses it), quantity, setup and run time. |
| **Left edge color** | Green = order on time, red = order late. |

Pin markers in front of the order number:

| Marker | Meaning |
|---|---|
| 📌 | Pinned **by time**: keep this start time. |
| 🔗 | Pinned **by sequence**: keep the order relative to the cards around it; times may slide. |
| 📍 | **Suggestion** from Auto-align or Pack, not yet pinned. The solver ignores suggestions. |
| ⚠ | Pinned, but the last plan could not honor it. Hover for the reason. |
| Amber dashed border | Pinned since the last *Plan around pins*: waiting to be planned. |

Hover any card for the full tooltip (machine, color, materials, what it feeds,
what it consumes). Double-click a card to jump to that order on the main board.

---

## 4. Lining up by hand

### Drag

Drag a card to another time, or to another lane **of the same work center**.
Takt won't let you drop it on a different work center. The dropped card is
immediately pinned **by time** at that spot, marked as hand-placed.

On a work center scheduled machine by machine, the lane you drop on **is the
machine the job will run on**. If the item's tooling does not fit that machine,
the drop is refused, the card goes back where it was, and the message names
the machines it does fit:

![A drop refused because the mold does not fit that machine](images/wc-10-mold-fit.png)

### Right-click

| Menu item | What it does |
|---|---|
| **Pin here (keep start time)** | Pin by time where the card is now. |
| **Pin sequence only (times may slide)** | Pin by sequence. |
| **Remove pin** | Shown only on pinned or suggested cards. Hands the operation back to the solver. |
| **Find on main board** | Close focus and jump to the order. |

![Right-click menu on a card](images/wc-06-menu.png)

### Sequence list

The **Sequence** tab in the planner panel lists the active work center's
operations in their current order. Move them with **▲ / ▼** into the order you
want, then press **Pack (preview)**. Takt places them in exactly that order,
each at the earliest time it can really start, and shows the before/after
comparison (see below). Nothing changes until you **Apply**.

![Sequence tab](images/wc-07-sequence.png)

---

## 5. Auto-align: lining up by rules

Auto-align lines up the active work center for you from sort rules, such as
*customer tier first, then due date*.

![Auto-align with a previewed lineup](images/wc-05-autoalign.png)

### Step by step

1. **Pick a preset**, or build your own sort order (below).
2. Choose how gaps are filled: **Backfill gaps** (default) or **Strict order**.
3. Leave **Keep my hand-placed pins** ticked to keep anything you dragged
   exactly where it is; Auto-align fills in around it.
4. Press **Preview**. Nothing is saved yet.
5. Read the **Current vs Proposed** table. Green means better, red worse.
6. **Apply** places the proposal on the board as 📍 suggestions, or
   **Discard** throws it away.
7. When the lineup looks right, pin it (section 6).

### Built-in presets

| Preset | Sort order |
|---|---|
| **Tier, then due date** | Customer tier (X first), then earliest due date. |
| **Due date** | Earliest due date first. |
| **Ship date** | Earliest linked sales-order ship date first (falls back to due date). |
| **Revenue at risk** | Highest linked sales value first, then due date. |
| **Released first, then due date** | Released → Firm Planned → Planned, then due date. |
| **Fewest setups** | Groups the same item together (groups ordered by their earliest due date), then due date. |
| **Most urgent first (slack)** | Least time to spare: due date minus remaining work. |
| **Color campaign (light to dark)** | Lightest color first, same colors together, then due date. Offered when a work center has color changeovers. |

### Building your own sort order

- **+ key** adds a rule. The first rule decides; later rules only break ties.
- **↑ / ↓** flips a rule's direction.
- **✕** removes a rule.

| Rule | Sorts on |
|---|---|
| Customer tier | Best tier among the sales orders served (inherited by feeder orders). Orders with no customer rank as **tier C**. |
| Due date | Production order due date. |
| Ship date | Earliest linked sales line ship date. |
| Revenue | Value of linked sales lines (feeder orders inherit it). |
| BC status | Released, then Firm Planned, then Planned. |
| Material ready | When the material arrives, so ready-to-run work goes first. |
| Item / setup group | Same item together to cut changeovers. |
| Order age | Order number (oldest first). |
| Slack | Due date minus remaining work time. |
| Color | Shade of the item's color, light to dark. Items with no recognized color go last. |

### Backfill vs strict

- **Backfill gaps (default).** A lower-ranked job may use an idle gap, but only
  if no higher-ranked job is delayed by it. Typical case: the top job is
  waiting for material, so the next job runs in the meantime.
- **Strict order.** No job starts before the job ranked above it. The sequence
  matches your rules exactly, but machines may sit idle.

In both modes Takt never places a job before it can really start: before its
material arrives, before its previous routing step finishes, or before the
orders that supply its components finish.

On a work center scheduled machine by machine, Auto-align also follows the
solver's rules for each machine: a job only goes on a machine its tooling
fits, and the changeover time is left between two jobs.

### Reading the preview

| Row | Meaning |
|---|---|
| **Late ops** | Operations on this work center that finish after their order's due date. |
| **Setups** | Item changes on each lane, a proxy for changeovers. |
| **Idle hours** | Gaps between jobs on each lane. |
| **Changeover hours** | Time spent changing color between jobs. Only on work centers with color changeovers. |
| **First to slip** | The highest-ranked order that would still be late. |
| **Finishes** | When the last job on this work center ends. |

A lineup that serves your best customers first often costs a few more setups
or some idle time. That trade is the planner's call, which is why nothing
changes until you Apply.

### Saving your own presets

**Save as preset** stores the current rules and fill mode under a name. You
are asked whether to **share** it:

- **Shared** presets are visible to every planner.
- **Personal** presets are only visible to you.
- Only the planner who saved a preset can delete it (✕ next to *your* presets).

> Without sign-in switched on, "you" means *this browser*. A preset saved on
> one PC will not show as yours on another.

---

## 6. Pinning a lineup

The **Lineup** section of the planner panel acts on the whole active work
center:

| Button | What it does |
|---|---|
| **📌 Pin by time** | Pin every card at its current start time. |
| **🔗 Pin by sequence** | Pin every card's position in the sequence; times may slide when the plant is re-planned. |
| **Unpin (keep as suggestions)** | Turns pins back into 📍 suggestions (the solver ignores them). |
| **Clear all** | Removes all pins and suggestions for this work center; the solver's own plan comes back. |

On a work center scheduled machine by machine, either kind of pin also keeps
the job on **its machine**.

**Pin by sequence** leaves a card you placed by hand at its time: a start you
dragged into place stays a 📌 time pin, and the rest of the lineup is sequenced
around it. **Pin by time** pins every card by time.

### Time or sequence?

| Use **📌 time** when… | Use **🔗 sequence** when… |
|---|---|
| A start is promised: customer visit, tooling, a mold change, a specific shift. | You care about the order of jobs, not the exact hour. |
| The job must not move. | You want Takt to absorb breakdowns and late material by sliding times. |

You can mix them: pin the critical few by time and the rest by sequence.

---

## 7. Plan around pins

Pinning only records your intent. To make the **whole plant** follow it,
press **▶ Plan around pins** in the focus header. The button pulses green and
shows a count when there are pins not yet planned.

What happens:

1. Takt reloads from Business Central and re-solves **every work center**,
   keeping your pins.
2. Work that **feeds** a pinned job is scheduled to finish **just in time**
   for it, not as early as possible, so it doesn't tie up capacity it
   doesn't need yet.
3. Work **downstream** of pinned jobs flows forward from them.
4. If a pin is impossible, Takt moves it **as little as it must** instead of
   failing the whole plan, and tells you why.

It takes as long as **Re-run schedule** does. The main board updates when it
finishes.

![Result summary after planning](images/wc-08-summary.png)

### The result summary

- **Late orders** before → after, plant-wide.
- **Pins honored** out of the total.
- **Solver status**: `feasible` or `optimal` is a normal finish. If you ever
  see *quick plan (solver ran out of time)*, the time limit was too short for
  a full answer; re-plan, or reduce the number of pins.
- **Conflicts**: each pin that could not be honored, how far it moved, and the
  **reason**. Click an order number to find it on the main board.

### Conflict reasons

| Reason | What it means | What to do |
|---|---|---|
| **material … not available until …** | A purchase order lands after the pinned time. | Expedite the PO, or pin later. |
| **previous step … on … finishes …** | The routing step before this one (on another work center) can't finish in time. | Pin the previous work center too, or pin later. |
| **feeder order … finishes …** | An order that makes a component for this job finishes later. | Pin or prioritize the feeder order. |
| **… is full at that time** | Pins (or running work) on this work center overlap: more jobs than machines. | Spread the lineup out, or use 🔗 sequence pins. |
| **(machine) is taken at that time** | Another pinned or running job is on that machine then, or the color changeover next to it needs the time. | Leave room for the changeover, move one of the jobs, or use 🔗 sequence pins. |
| **this item's mold cannot run on (machine)** | The pin names a machine the tooling does not fit, usually because the compatibility rules changed after it was pinned. Takt used a machine that fits. | Re-pin on a machine it fits, or remove the pin. |

Conflicting cards show **⚠** and their tooltip explains the conflict:

![Tooltip on a pin that could not be honored](images/wc-09-conflict-tip.png)

### On the main board

After planning, pinned operations show **📌** (or **🔗**) in front of the
order number on the main board as well. A pin that could not be honored has a
dashed outline, and its tooltip shows the reason.

![Pinned operations on the main board](images/wc-11-main-pins.png)

### Every solve keeps your pins

Pins are not a one-off. Every solve keeps them until you clear them:
**Re-run schedule** on the main board, *Plan around pins*, **Ask AI**
what-if scenarios, and the capacity check behind **Planner** proposals.

Pins are saved as you make them, so they are still there after the site
restarts or is updated. A pin is dropped on its own once its operation is no
longer open in Business Central (the order was finished or closed).

---

## 8. Walkthrough: run a molding center as a color campaign

A complete example on a molding work center with four machines and color
changeovers.

1. On the main board, click the molding work center's name. Focus opens with
   one lane per machine.
2. In the planner panel (**Planner** if it's hidden), **Auto-align** tab,
   choose the preset **Color campaign (light to dark)**.
3. Press **Preview**. Compare **Changeover hours** and **Late ops** between
   Current and Proposed. The solver's own plan already weighs changeovers
   against due dates, so a strict light-to-dark order usually saves some
   changeover time and costs some lateness. Whether that trade is worth it is
   your call; **Discard** if it is not.
4. Happy with it? Press **Apply**. Cards move into the new lineup with **📍**.
5. One job must start on Thursday morning for a customer visit. Drag it to
   Thursday 06:00 on the machine you want. It becomes **📌** (hand-placed). If
   its mold does not fit that machine, Takt says so and names the ones it
   fits.
6. Press **🔗 Pin by sequence** in the Lineup section to lock the rest. Your
   hand-placed card keeps its 📌 time pin.
7. Press **▶ Plan around pins**. When the solve finishes the summary appears.
8. Read the summary. **Late orders** before → after tells you what the
   lineup cost the plant as a whole. A conflict means a job could not start
   where it was pinned, typically because its **material** arrives later or a
   **feeder order** finishes later. Expedite the purchase order, pin the
   feeder's work center too (add it with **+ Add work center…**), or accept
   the shift.
9. **Close** focus. The main board now follows your lineup; pinned jobs
   carry 📌 or 🔗.

To undo it all: open the work center again and press **Clear all**, then
**Plan around pins** (or **Re-run schedule**).

---

## 9. Known limits

| Limit | Detail |
|---|---|
| **Pinning a whole busy center can raise lateness elsewhere** | A fixed lineup takes freedom away from the solver. Pin the jobs that matter by time, and use 🔗 sequence for the rest. Compare **Late orders** before and after in the summary. |
| **Auto-align estimates feeder timing from the current plan** | If feeders move during *Plan around pins*, some suggested start times become unreachable and show as conflicts. Re-run Auto-align after planning to tighten the lineup. |
| **Pinned times are not written to BC** | Write-back sends production order due dates. Pinned operation start times and the machine a job was pinned to stay in Takt. |
| **Planned orders** | Pinned **Planned** orders are scheduled like any other, but are never written back. Firm them in BC first. |
| **Display lanes are Takt's** | On work centers that are not scheduled machine by machine, a lane is a Takt display assignment, not a BC field. |
| **Sign-in** | Without sign-in switched on, anyone who can open the site can move a lineup, and a pin's author is recorded as the browser, not a person. |

---

## 10. Quick reference

| I want to… | Do this |
|---|---|
| See one work center up close | Click its name on the main board |
| Compare two work centers | **+ Add work center…** |
| Put one job at a fixed time | Drag it there (pins by time) |
| Put one job on a specific machine | Drag it to that machine's lane |
| Keep the order but let times move | Right-click → **Pin sequence only** |
| Line up by customer tier | Auto-align → **Tier, then due date** → Preview → Apply |
| Run light colors before dark | Auto-align → **Color campaign (light to dark)** → Preview → Apply |
| Line up in my own order | **Sequence** tab → ▲▼ → **Pack** → Apply |
| Save my sort rules | **Save as preset** |
| Lock the lineup | **📌 Pin by time** or **🔗 Pin by sequence** |
| Make the plant follow it | **▶ Plan around pins** |
| Find why a pin moved | Hover the ⚠ card, or read the summary |
| Start over | **Clear all**, then re-plan |
