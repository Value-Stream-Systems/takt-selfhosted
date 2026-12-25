# Takt Warehouse — Manual

Takt Warehouse sits on top of Business Central advanced warehousing (directed
put-away and pick). Business Central stays the system of record: Takt reads the
warehouse, plans on it, directs the work, and writes back only through the same
reports and codeunits the Business Central client uses.

- **Control tower** — `/warehouse` (supervisors, planners)
- **Handheld task app** — `/warehouse/tasks` (warehouse workers)

Without a Business Central connection Takt opens a **demo warehouse** so every
screen can be tried. The demo has deliberate problems — stock stuck on the
receiving dock, empty pick faces with reserve behind them, a blocked bin, fast
movers slotted at the far end, missing master data — one for each feature.

## Contents

1. [What it adds to Business Central](#what-it-adds-to-business-central)
2. [The control tower](#the-control-tower)
3. [The handheld task app](#the-handheld-task-app)
4. [How the engines decide](#how-the-engines-decide)
5. [Connecting to Business Central](#connecting-to-business-central)
6. [Write-back](#write-back)
7. [Settings](#settings)
8. [Limits](#limits)

## What it adds to Business Central

| Business Central | Takt Warehouse |
|---|---|
| Warehouse shipments made one order at a time, or by filter | Orders grouped by customer or ship-to, ranked by value, checked against pickable stock, released together |
| "Nothing to handle" when a pick cannot be created | Every order that cannot ship, with the reason and the fix |
| Pick worksheet: filter and sort by hand | Waves by carrier, timed back from the cut-off |
| One pick document per order or zone, sorted by bin ranking | Orders batched into pick walks, stops in shortest-route order |
| Bin Ranking typed in once | Rankings and re-slotting moves from travel distance and pick history |
| Replenishment when Min. Qty. is breached and someone runs it | Replenishment driven by the orders waiting on each face |
| Counting by calendar period | Counting by risk, plus a count after every short pick |
| Cross-dock calculated when the receipt is posted | Cross-dock planned from expected receipts, before the truck arrives |
| No doors, no times | Dock door schedule solved with CP-SAT |
| No view of work as hours | Labour by day and function against the roster |
| Cubage and weight stored, not used | Carton and pallet plan per order |
| No scanning app | Handheld task app with a directed queue and interleaving |
| An order in pieces from a bin of cases becomes four pick lines with a breakbulk | One task, shown and confirmed in cases |
| Replenishes fixed bins only | Also tops up floating pick bins for the orders waiting |
| A pick against a reserve bin stops the rest of that bin being moved | Reserve is brought down first, as movements, and the pick is created afterwards |
| Production picks when the order is released | Line-side staging timed to the Takt schedule |
| A bin's stock by item and lot; nothing says what stands on which pallet | License plates: a pallet, carton or tote put away, moved, picked or counted with one scan, checked against the bin on every load |

## The control tower

The left menu has a badge wherever something needs attention.

### Today

**Overview** — orders due, how many are ready, value at risk, line fill from
pickable stock, receiving backlog, setup health. *The day on one clock* shows
dock doors, pick waves and production staging on one timeline with the carrier
cut-offs. *Needs attention* lists problems most urgent first; click one to open it.
**Briefing** (top right) summarises the shift; with Azure AI Foundry configured
it also answers questions.

**Shipments** — released sales orders that have no warehouse shipment yet. This
is where the planner decides what the warehouse gets next.

- **Group by** customer, ship-to or order. **Rank by** highest value, earliest
  ship date, best fill or most orders. **Show** narrows to one stock status.
- Each order is checked against what can be picked after the shipments already
  with the warehouse have had theirs:

| Status | Meaning |
|---|---|
| Ships now | Every line can be picked from the pick bins |
| After let-down | The stock is on site, in reserve or on the receiving dock |
| Partly short | Some of it is not there |
| No stock | None of it is there |

- Open a group to see its orders, and an order to see its lines.
- Tick what to release, then choose how the orders are **combined**: *Same
  ship-to* puts a customer's orders for one address on one warehouse shipment,
  *Same customer* one shipment per customer, *All selected* everything ticked
  on a single shipment, *One per order* keeps them apart. The line beside it
  says how many shipments that makes. Orders for different addresses can share
  a warehouse shipment: they are picked and staged together, and Business
  Central still posts a separate sales shipment for each order.
- *Create warehouse shipments* shows what Business Central will create, then
  creates it. The orders move to Orders and Waves. No pick is created yet.

**Orders** — every order against stock that can actually be picked. Statuses:

| Status | Meaning |
|---|---|
| Ready | Every line can be picked now |
| Partial | Some lines can be picked |
| Blocked | Nothing can be picked, or the order ships complete and one line is short |
| Released | Already on the floor |

Click an order for its lines: which bins Takt would take from, and for short
lines the reason and fix. Reasons, in the order a supervisor can act on them:

| Reason | Fix |
|---|---|
| On hold after a short pick | Count the bin (a count task is queued automatically) |
| Received but not put away | Register the open put-away |
| In reserve storage, pick face empty | Replenish the face |
| On quality hold | Move it to a pick bin |
| In a bin blocked for outbound movement | Clear Block Movement or move the stock |
| Went to orders shipping earlier | Re-prioritise or wait for supply |
| Arriving on a purchase order | Cross-dock on arrival, or expedite if it lands after the ship date |
| No stock, nothing on order | Buy or make the item |

**Waves** — the release plan. Waves are cut **by carrier** or **by customer**;
the switch is at the top of the plan. By carrier suits a warehouse that ships
to truck times. By customer suits one where most orders carry no shipping
agent: each customer's orders for a day form their own waves, the most urgent
customer first and then the one with the most value to ship, and a customer
whose orders leave on different carriers is picked for the earliest cut-off.
Each wave shows its cut-off, the time picking
must finish (cut-off minus the carrier's pack buffer), the work in it, when it
will run if waves are released in order, and how much time is spare. Click a
wave to see its pick walks on the map, the stop list, and the packing plan.
**Release** puts the wave on the floor. With Business Central it first shows
what it will create. A pick is created only for a shipment the pick bins can
cover. A shipment with stock still in reserve is **held**: its let-downs are
created as movements instead, and the shipment returns to the release plan
once they are registered. See [Bringing reserve down first](#bringing-reserve-down-first).

Business Central creates one pick for a whole warehouse shipment, so orders
combined on a shipment stay together: they are planned in the same wave (by the
earliest ship date among them), held together if any of them is waiting on
reserve, and released together. If Business Central refuses a pick, the wave
stays planned and the message says why.

**Replenishment** — top-ups the day's orders need, soonest cut-off first, then
faces below minimum. The lower table proposes Min./Max. Qty. from pick history.
Items with no fixed pick bin are covered too: a whole reserve bin is brought
down, and the table says where it comes from and why Takt chose the pick bin.
*Create movements in Business Central* shows the movements first and creates
them when confirmed. They are created open and appear on the handhelds as
urgent tasks; each is registered when the stock is in the pick bin. In the
demo, *Queue as tasks* does the same without Business Central.

**Production** — production orders starting in the next 48 hours with the state
of each component: staged, being picked, ready to pick, or short (with the
reason). With a live Takt schedule the start times are the finite-capacity
ones. On Business Central data, *On hand, but not pickable* lists components the
scheduler counts as available that sit on the receiving dock, on quality hold or
in blocked bins.

**Tasks** — the work queue, open exceptions (short picks, count variances,
skipped tasks) and today's output per worker.

### Flow

**Dock** — one appointment per inbound order (purchase order, transfer from
another location, sales return) and per carrier load, assigned to doors. Click an appointment to pin it to a door and time; the planner schedules
the rest around pins.

*Counted on the dock*, at the top of the tab, lists the deliveries workers have
counted on the handheld and not yet posted. Open one to see its lines and the
lot and serial numbers scanned. **Post receipts** shows what Business Central
will be asked to do, then posts: the warehouse receipt is created if the order
has none, the counted quantity goes into Qty. to Receive, lots and serial
numbers are written as item tracking on the order line, and the receipt is
posted. Business Central creates the put-aways, which come back as tasks. A
line marked *not as expected* is one where the dock scanned a lot or serial
number other than the ones entered on the order: the number scanned is what is
posted. See [Receiving a delivery](#receiving-a-delivery).

**Cross-dock** — expected receipts and dock stock matched to orders that are
short and ship within the cross-dock window.

**Plates** — every license plate in use: what it is, where it is, what is on
it and which order it belongs to. Open one for its lines, the plates standing
on it and its history. *New labels* makes numbers for plates to stick on later
and opens their labels to print. *Plates that do not agree with their bin*
lists where plates hold more of an item than the bin does; *Count this bin*
sends the count to the handheld. See [License plates](#license-plates).

![License plates in the control tower](images/wh-plates.png)

**Labour** — hours of receiving, put-away, picking, packing, replenishment and
counting per day against roster capacity; labour standards; productivity.

### Improve

**Map** — the warehouse drawn from its bin codes. Views: occupancy, pick heat,
replenishment, stock age, travel cost, bin role.

**Slotting** — moves that put the most-picked items in the cheapest faces, and
travel-based Bin Rankings.

**Counts** — today's count list by risk.

**Setup** — configuration health, a bin generator, and planning settings.
Connected to a Business Central **sandbox**, it also offers *Sandbox utilities*:
clear the open picks, then the warehouse shipments, so the same orders can be
planned again from scratch. Shipments with anything picked or shipped are left
alone. Business Central refuses both outside a sandbox.

## The handheld task app

Open `/warehouse/tasks` on any device with a browser. Barcode scanners that act
as a keyboard work as they are: the scan lands in the focused field. On Honeywell
Android scanners, the Takt Warehouse app (`android/`) shows the same screens and
takes scans directly. The screens below are the app running against the demo
warehouse.

### Setting up a scanner

When sign-in is on, each scanner is **paired** once and each worker needs a
**PIN**. A supervisor does both in the control tower under **Scanners & PINs**
(see [AUTHENTICATION.md](AUTHENTICATION.md) for the rules behind it).

1. Choose **Pair a scanner**. Takt shows a QR code, the Takt address and an
   8-character code. The code works once and expires after 10 minutes.

    ![Pairing a scanner from Scanners & PINs](images/wh-scanners-01-pair.png)

2. On the scanner, open the Takt Warehouse app and **scan the QR code**. To pair
   by hand, type the address and the code exactly as shown. Your own Takt address
   appears in place of the one in the picture. Give the scanner a name the
   supervisor will recognise.
3. The scanner appears in the list with who paired it, when it was last seen and
   who is using it. **Revoke** stops a lost or retired scanner at once.
4. Under **Worker PINs**, set a 4–8 digit PIN for each worker.

![A paired scanner and the worker PIN list](images/wh-scanners-02-list.png)

### Signing in

| Pair the scanner (once) | Scan your badge or tap your name | Enter your PIN |
|---|---|---|
| <img src="images/wh-app-01-pair.png" width="250" alt="The pairing screen in the scanner app"> | <img src="images/wh-app-02-badge.png" width="250" alt="The badge screen with the worker list"> | <img src="images/wh-app-03-pin.png" width="250" alt="The PIN screen"> |

Five wrong PINs lock the badge for five minutes. **Sign out** (top right of every
task screen) returns the scanner to the badge screen for the next worker.

### Working a task

1. The app shows **one task**: where to go, what, how many, and why it is next.
2. **Scan the bin.** A wrong bin is refused and the app repeats where to go.
3. For put-aways, top-ups and moves, **scan the destination bin**.
4. **Confirm the quantity.** The number pad opens with the planned quantity
   filled in; `−` and `+` adjust it.
5. The next task appears.

| Go to the bin | A wrong bin is refused | Then the destination |
|---|---|---|
| <img src="images/wh-app-04-task.png" width="250" alt="An urgent top-up task showing the bin to go to"> | <img src="images/wh-app-05-wrong-bin.png" width="250" alt="The wrong bin message"> | <img src="images/wh-app-06-place.png" width="250" alt="The destination bin step"> |

| Confirm the quantity | A pick: tote, order and pick-by time |
|---|---|
| <img src="images/wh-app-07-quantity.png" width="250" alt="The quantity step with the number pad"> | <img src="images/wh-app-08-pick.png" width="250" alt="A pick task in a pick walk"> |

A pick names the **tote** the item goes in, the **order**, and the time the wave
must be picked by. The header shows how many stops are left in the walk.

Where there is no bin label to scan, **I'm at …** confirms the bin by hand.
*Can't do this task* hands the task to someone else and tells the supervisor.

### How the next task is chosen

1. Whatever the worker has in hand.
2. A top-up that a queued pick is waiting on, or a count after a short pick.
3. The next stop of the worker's own pick walk; otherwise the most urgent free
   walk, which the worker then owns.
4. On the way to that stop, one put-away, top-up or count that adds little
   walking — only if the wave has at least 20 minutes to spare, and never two
   in a row.
5. Otherwise the highest-priority open task, nearest first.

### Receiving a delivery

**Receive** at the top of the handheld counts a delivery against its order.
Three kinds of order arrive through a warehouse receipt, and all three are in
the list:

| Order | What can be counted |
|---|---|
| Purchase order | What is outstanding on the order |
| Transfer order from another location | What that location has shipped and is in transit. A line that has not been shipped yet is not shown |
| Sales return order | What the customer has still to send back |

Nothing is posted from the handheld; the supervisor posts the receipt from the
Dock tab.

1. Scan the order, or tap it in the list. Orders already being counted come
   first, then the ones expected soonest.
2. Scan an item, or tap its line. The line shows what was ordered and what has
   been counted so far.
3. Enter what arrived, in the unit the order is written in (cases, with the
   pieces as an alternative). For an item whose tracking code asks for it:
   - **Lot**: scan or type the lot. A GS1 barcode fills in the lot and its
     expiration date together. The date is asked for when the item uses
     expiration dates, and is required where the tracking code says it must be
     entered by hand and the lot is new.
   - **Serial numbers**: scan each one; every scan counts one unit.
   A delivery in two lots is two counts on the same line.
4. *Save count*. A count can be removed until it is posted.

More than the order has outstanding is refused: receiving over the order is a
purchasing decision. A partial delivery is simply a smaller count; the rest
stays on the order.

**Lot and serial numbers that are already on the order.** Business Central may
hold the numbers before the truck arrives. The line then lists them, and
tapping or scanning one takes it with the quantity still to come.

- *Purchase order or sales return*: someone entered them on the order ahead of
  the delivery, from the vendor's packing list for example. They are what to
  expect, not a rule. A different number is taken once the worker has said so
  twice: scan it and save, or save twice when it was typed. The count is marked
  *not expected*, and the supervisor sees the difference before posting. When
  the receipt is posted, the number scanned is what goes into Business
  Central; expected numbers that did not arrive are cut back only as far as
  the line would otherwise hold more than is outstanding, so what is still to
  come keeps its numbers.
- *Transfer order*: the lots were posted when the other location shipped, so
  nothing else can be on the truck. A number that is not in transit is
  refused, as is more of a lot than was shipped. No expiration date is asked
  for; the lot has one already.

A sales return asks for a lot or serial number where the item's tracking code
asks for one on sales returns, which need not be the same as on purchases.

| The order | Counting a lot | A lot the order did not expect |
|---|---|---|
| <img src="images/wh-receive-order.png" width="250" alt="A purchase order being received"> | <img src="images/wh-receive-count.png" width="250" alt="Counting a lot against an order line"> | <img src="images/wh-receive-expected.png" width="250" alt="A lot other than the ones entered on the order"> |

![Deliveries counted and waiting to be posted](images/wh-receive-post.png)

### Counting an item with lots or serial numbers

Business Central posts a count of a tracked item lot by lot, so one total is
not enough. For such an item the count screen asks for what is in the bin:

- **Lots**: scan a lot, enter how many of it are there, *Add lot*; repeat for
  every lot on the shelf.
- **Serial numbers**: scan every unit.

As with any count, the expected lots and quantities are not shown. Each
difference is recorded for the supervisor on its own: a lot that is short, a
lot that should be there and is not, a lot Takt did not know was in the bin.
The bin then holds exactly the lots that were found.

<img src="images/wh-count-by-lot.png" width="250" alt="Counting a bin lot by lot">

### License plates

A license plate is a number on a pallet, a carton or a tote. Takt knows what
is on it (items, lots, serial numbers, quantities), which bin it is in and
which plate it stands on, so the whole thing is handled with one scan.

A plate is not a second stock figure. It says which of the stock Business
Central has in a bin stands together. Everything done with a plate is an
ordinary put-away, movement or pick in Business Central.

**Numbers and labels.** Plates are numbered `LP000001` onward. With a GS1
company prefix in the settings, a plate made for shipping is numbered with an
SSCC-18 and its label is GS1-128, as carriers and retailers read it. Labels
are 4 × 6 inch and print from the browser: *Label* on a plate on the handheld,
*Print label* or *New labels* on the Plates tab. The same labels can be
downloaded as a Zebra (ZPL) file.

| What | How, on the handheld |
|---|---|
| Build a pallet on the dock | In **Receive**, tap *New pallet* (or scan a pallet label printed earlier). The counts that follow go onto it; a pallet can hold several items. It becomes stock when the receipt is posted |
| Put a pallet away | **Look up**, scan the pallet, *Move*, scan the bin. Every put-away line the pallet covers is confirmed to that bin in one go. A put-away task whose stock stands on a pallet offers this as *Put away pallet … whole* |
| Move a pallet | The same: scan the pallet, *Move*, scan the bin. Plates standing on it go along |
| Take from a pallet | Scan the pallet instead of the bin. The quantity comes off that pallet; all of it, and the pallet itself travels |
| Pick a full pallet | A pick shows whole pallets of the item that are no bigger than the pick. Scan one and it goes to shipping as it stands, as that order's shipping plate |
| Pick into a carton or pallet | On a pick, tap *New carton* or *New pallet*, or scan a plate label. The picks of that order go into it until another is chosen |
| Stand a carton on a pallet | Look up the carton, *Put on a pallet*, scan the pallet |
| Count a bin with pallets | The count lists the pallets Takt has there. Scan or tap the ones that are there and enter only what stands loose |

Rules that keep it quick and right:

- **A scan is only asked for when it matters.** Stock taken without scanning
  a pallet comes off the loose stock in the bin first, then off the pallet when
  only one pallet in the bin holds the item. Only when several do must the
  worker scan the one taken from.
- **Two pallets of one put-away line** go to two bins. Takt splits the line;
  Business Central registers it once, with both bins.
- **One received line that Business Central sends to two bins** (the pick
  face up to its Max. Qty., the rest to reserve) is a put-away task for each
  bin. A pallet of it still goes to one bin in one scan.
- **A pallet in a pick bin is broken down.** Its stock is loose there and the
  plate is closed. A pallet with more than one item is refused at a pick bin:
  that is one item's place.
- **A pallet whose receipt is not posted cannot be moved.** It is not stock
  yet.
- **A count by plate puts plates right as well.** A pallet that was expected
  and not seen is marked missing and reported; one found in another bin is
  moved to where it was found and reported.
- **Shipping plates leave on their own.** A staged plate is marked shipped
  once Business Central has posted its shipment.

| Building a pallet on the dock | Putting it away | A whole pallet for a pick | Picking into a carton | Counting by pallet |
|---|---|---|---|---|
| <img src="images/wh-plate-receive.png" width="170" alt="Counting onto a pallet"> | <img src="images/wh-plate-move.png" width="170" alt="Moving a pallet"> | <img src="images/wh-plate-whole.png" width="170" alt="A pick offered a whole pallet"> | <img src="images/wh-plate-pick.png" width="170" alt="Picking into a carton"> | <img src="images/wh-plate-count.png" width="170" alt="Counting a bin by its pallets"> |

![License plate labels: a shipping container code and a storage pallet](images/wh-plate-labels.png)

**In Business Central** plates are found as *Takt License Plates*: a list and
a card with the lines on each plate and the plates standing on it. They are
read-only there; Takt keeps them and mirrors every change within moments,
without the worker waiting for it. If Takt's own store is ever lost, the
plates are taken back from Business Central.

### Looking up a bin, an item, a pallet or a lot

**Look up** at the top of the handheld opens a screen that changes nothing
until a pallet is moved from it. Scan or type:

- a **bin**: what Takt has in it, in cases and loose pieces, how much of it
  open picks have claimed, its lots with expiration dates, and the open tasks
  that touch it;
- an **item**: every bin it is in, pick bins first and nearest the dock first,
  and how much is free to pick;
- a **pallet, carton or tote**: what is on it, the bin it is in, what stands
  on it, and *Move*, *Put on a pallet* and *Label*;
- a **lot or serial number**: the item, its expiration date, whether it is
  blocked, and the bins it is in.

A bin also lists the plates in it, and an item the pallets that hold it.

Tapping an item in a bin, or a bin under an item, looks that up in turn.
*Back to the task* returns to the work in hand, exactly where it was left.

<img src="images/wh-lookup-bin.png" width="250" alt="Looking up a bin on the handheld">

### Short picks

Entering less than the planned quantity on a pick records a **short pick**. The
app warns before it is confirmed.

A short pick puts the pick face **on hold**: Takt stops offering it to orders,
queues an urgent count, and returns the unpicked quantity to planning. The
count asks how many are in the bin without showing the expected quantity. It
releases the hold and records any variance for the supervisor.

| Picking less than planned | The count that follows |
|---|---|
| <img src="images/wh-app-09-short.png" width="250" alt="The short pick warning"> | <img src="images/wh-app-10-count.png" width="250" alt="The urgent count after a short pick"> |

### Cases and pieces

Customers often order in pieces while the warehouse holds cases. Business
Central then writes four lines for one order line: take 1 case, place 12
pieces (a *breakbulk* inside the bin), take 12 pieces, place them in the ship
bin. The work is one case carried to shipping.

Takt shows that as one task in the unit the bin holds:

- A quantity that is a whole number of cases reads **2 CA**, with
  `2 CA = 24 EA · 12 per CA` underneath, and is confirmed in cases.
- A quantity that is not reads in pieces, with `3 CA + 2 EA` underneath.
- A short pick is entered in cases too.
- Counts are entered in pieces.

Breakbulk lines never reach the handheld. When the pick is registered, the
connector sets them to open exactly the cases the confirmed picks used: loose
pieces already in the bin are used first, a short pick opens fewer cases, and a
pick that was not confirmed opens none.

### Lots and serial numbers

Business Central decides which lot a pick asks for when it creates the pick:
first-expired-first-out, the expiration rules, and any lot the order itself
names. Takt does not second-guess that. It shows the choice, checks what is
scanned, and registers what was really taken.

For an item whose tracking code has *Lot* or *SN Warehouse Tracking* on, the
handheld adds a step after the bin:

- The lot on the line is shown with its expiration date. Scanning it confirms
  it; *It is lot …* does the same without a scanner.
- Scanning **another lot** that is in the bin replaces it. The screen then
  reads the new lot with *instead of …* underneath, and that lot is what is
  registered.
- A line with no lot (a location that does not pick by expiration) lists the
  lots in the bin, first to expire first. One is scanned or tapped.
- A lot that is not in the bin, is blocked on its Lot No. Information card, or
  has expired on an item with strict expiration, is refused with the reason.
- Serial numbers work the same way. Business Central writes one line for each
  unit, so each unit is one scan.

Barcodes: a GS1 barcode (GS1-128 or DataMatrix) is read for its lot `(10)`,
serial number `(21)` and expiration date `(17)`. Any other barcode is taken as
the lot or serial number itself.

| Another lot scanned | The rest from elsewhere |
|---|---|
| <img src="images/wh-lot-override.png" width="250" alt="A scanned lot replacing the one on the line"> | <img src="images/wh-rest-elsewhere.png" width="250" alt="Choosing where the rest of a pick comes from"> |

### When a task is not done the way it was asked

One task is one Business Central line, and the floor does not always agree
with it. A task can be confirmed in **parts**, each with its own quantity,
bin, lot and unit:

- **The rest is in another bin.** Enter what was taken, choose *The rest is in
  another bin*, and scan the bin the rest comes from. Takt lists the nearest
  bins that hold the item. The bin must hold the item with stock no other pick
  has claimed.
- **Two lots for one line.** The same, staying in the bin: *same bin, another
  lot*.
- **Another bin from the start.** Scanning a different bin is refused the
  first time. Scanning it a second time means it.
- **Another unit.** Where a bin holds both cases and loose pieces, the
  quantity screen offers both units. A part taken from another bin is counted
  in the unit that bin holds.
- **A put-away that does not fit.** *The rest goes elsewhere*, then scan the
  bin it went into.

Confirming less than the whole quantity without saying where the rest is
remains a short pick.

The **Tasks** tab lists what was confirmed, part by part, with the lot or
serial number and where it differs from the line. When it is registered the
connector splits and changes the Business Central lines to match (the same
functions as *Split Line* and *Change Unit of Measure* on the pick), then
registers, in one transaction: if Business Central refuses any part, nothing is
changed.

![Confirmed tasks with lots and differences from the line](images/wh-confirmed-parts.png)

### Bringing reserve down first

When Business Central puts a pick against a reserve bin, only what is left in
that bin can still be moved, so the pallet cannot come down in one piece. And
when the reserve bins are not pick bins, a pick created while the floor is
short gets a line with no bin. Takt avoids both by ordering the work:

1. It works out which items the pick bins cannot cover for the orders waiting.
2. It creates the let-downs as Business Central movements, a whole reserve bin
   at a time. Reserve comes down bottom-up: the rack over the item's pick bin
   first, lowest level first; then the lowest level in other racks, same aisle
   and nearest first; bins outside the racks last.
3. Each goes into the rack pick bin the item is already in, else the one it was
   last picked from, else the nearest free pick bin on the floor. One pallet's
   worth to a bin.
4. On the handheld a let-down is an urgent task, ahead of the picks. It is
   registered when confirmed and posted.
5. Only then is the pick created, so Business Central takes it from the floor.

Nothing in reserve is ever on a pick, so a pallet can also be brought down by
hand at any time, in Takt or in Business Central.

### Picks Takt will not hand out

Two kinds of Business Central pick line are left out of the queue and counted
on the Overview instead:

- **No bin.** Business Central created the line without finding stock
  (*Always Create Pick Line*). Nobody can be sent for it. The usual cause is
  stock sitting in reserve bins that cannot be picked from; see Replenishment.
- **No place line.** The take line is there but its place line was deleted, so
  Business Central could not register it.

## How the engines decide

**Layout.** Business Central has no bin coordinates. Takt reads aisle, bay,
level and position from the bin code. A code is split into runs of letters and
runs of digits, so `03-12-2`, `A-01-B3`, `S01A07` and `A 1 C2` read the same
way whatever the punctuation. The shape most of a location's bins share is its
rack: two parts are aisle and bay, three add the level, four add the position
within the bay (`A-01-B3` = aisle A, bay 1, level B, position 3). The order is a
setting where a site numbers differently. Takt assumes parallel aisles running
from the dock wall with a cross aisle at each end. Bins of any other shape —
RECEIVE, SHIP, `C ROW` — are placed along the dock wall.

**Pickable stock.** A bin's stock is pickable when its bin type allows picking,
it is not blocked for outbound movement, not dedicated, and not the adjustment
or to-production bin. Quantity already on open pick lines is excluded.

**Allocation.** Demand takes pickable stock in ship-date, then priority order;
production components go ahead of same-day shipments. Within an item the
best-ranked bin is used first, as Business Central does. A ship-complete order
that cannot ship in full gives its stock back to later orders.

**Waves.** Orders are grouped by ship date and carrier, most urgent customers
first, cut at the line limit without splitting an order. Each production order
is its own wave, due before the operation starts.

**Pick walks.** Orders are batched up to the walk limit: start with the order
reaching deepest into the warehouse, then add whichever lengthens the walk
least. Stops are ordered by nearest neighbour, improved with 2-opt.

**Slotting.** A face costs its round trip from the dock plus a penalty above
level two. Items are taken most-picked first and moved to the cheapest free
face that fits, if that cuts their travel by a fifth or more. A vacated face
becomes available to the next item, so the list runs top to bottom.

**Replenishment.** A face is topped up to Max. Qty. when queued demand exceeds
what it holds, or when it is below Min. Qty. Stock comes from the lowest-ranked
reserve bin, oldest first. Reserve held in cases comes down in whole cases: as
many as fit under Max. Qty., more when the waiting orders need more, and one
when the face is below minimum and not even one fits. An item with no fixed pick bin gets exactly what the
waiting orders are short: into the pick bins it is already in, then the one it
was last picked from, then the cheapest free pick bins, never more than a bin
holds.

**Counts.** Score = short-pick hold (always first) + past adjustments + stock
value + pick activity + overdue against the counting period + nearly empty.

**Dock.** CP-SAT assigns each truck a door and start: one truck per door,
inbound inside receiving hours with deliveries that orders wait on first,
outbound finishing at the cut-off.

**Cartons.** First-fit-decreasing into the largest carton, then every carton is
swapped for the smallest that still holds its content. Orders larger than four
large cartons, or with a unit that fits no carton, go on pallets.

**Labour.** Lines and units per day and function, multiplied by the labour
standard. After 15 confirmed tasks of a kind, the observed median replaces the
standard.

## Connecting to Business Central

1. Publish **Takt Connector 1.0.0.20** or later (see `al/README.md`).
2. Assign the **Takt Conn** permission set to the Entra application. People
   who want to see license plates in Business Central get **Takt License
   Plates - View**. If another
   extension hooks into warehouse posting, assign its permission set too
   (Insight Works: **IWORKS COMMON**; Microsoft's E-Documents: **E-Document -
   Basic**); Business Central names the missing table in the error when one
   is needed.
3. A location that has never had its *Movement Worksheet* page opened has no
   worksheet, and Business Central cannot create a movement for it. Open the
   page once for the location; Takt says so when it is missing.
4. Set the `BC_*` variables (see the main README).
5. Open `/warehouse`. Takt loads the first location with *Directed Put-away
   and Pick*; to choose another, enter its code under **Setup > Planning
   settings > Location**, save, and press **Reload**. If the
   warehouse data cannot be read (older connector, no location with bins), the
   demo warehouse opens with a notice saying why.

Takt reads: locations, bin types, zones, bins, bin contents, item units of
measure, open sales order lines with their ship-to, warehouse shipments and lines, open warehouse activities, warehouse
entries for the history window, open purchase lines, inbound transfer lines,
sales return lines, the lot and serial numbers already entered on those,
released production order components, warehouse employees.

Outbound demand is what has been **released to the warehouse** — warehouse
shipment lines and released production components. Released sales orders with
no warehouse shipment are listed under Shipments and are not planned until a
shipment is created for them.

## Write-back

Every write is a dry run first: Takt lists what it would send, and sends it
only when the supervisor confirms.

| Action | How it reaches Business Central |
|---|---|
| Create warehouse shipments | `createShipment` on the location — report *Get Source Documents*, once per order onto the same shipment |
| Release a wave | `createPick` on each warehouse shipment — report *Whse.-Shipment - Create Pick*. The picks Business Central creates are then adopted as tasks and grouped into pick walks; the bins stay as Business Central chose them. |
| Confirmed picks and put-aways | Qty. to Handle set per line, then `register` — the connector sets the breakbulk lines to match, then runs codeunit *Whse.-Activity-Register* |
| The same, where a task was done differently from its line | `registerParts` — the connector splits the lines into the parts confirmed, sets the bin, lot, serial number and unit on each, then registers as above. One transaction |
| Let-downs and top-ups, before the picks | `createMovement` through the movement worksheet, one movement for each unit of measure in the bin. Created open; registered like any other activity when the task is confirmed |
| Confirmed re-slotting moves and top-ups queued in Takt only | `createMovement`, Qty. to Handle set, then registered |
| Bin Rankings | PATCH on the bin |
| Min./Max. Qty. | PATCH on the bin content |
| Receipts counted on the dock | `createReceipt` (purchase order) or `createReceiptFrom` (transfer, sales return) on the location when the order has no warehouse receipt (report *Get Source Documents*), then `postReceipt` on the receipt: Qty. to Receive on the counted lines, the item tracking of the order line made to say what was scanned, codeunit *Whse.-Post Receipt*. Nothing is committed unless the whole receipt posts |
| Count results | Listed for the Whse. Phys. Invt. Journal, lot by lot for tracked items; not posted automatically |
| A pallet put away or moved | Nothing of its own: the put-away lines it covers are registered (`registerParts` with the bin it went to), and stock on no put-away becomes movements, as above |
| License plates | `syncPlates` on the location: each changed plate with its lines, written to the connector's own tables. Sent on its own, without a preview: it changes no stock |

In the demo, rankings and limits are applied to the demo warehouse directly.

## Settings

Stored in `takt_warehouse.json` beside the planner settings
(`TAKT_WAREHOUSE_SETTINGS` overrides the path). Tasks, waves and exceptions are
in `takt_warehouse.db` (`TAKT_WAREHOUSE_DB`).

| Setting | Default | Meaning |
|---|---|---|
| `location` | first directed location | Business Central location code |
| `layout.token_order` | read from the bin codes | Which part of the bin code is which: `aisle`, `bay`, `level`, `position`. Name a part anything else to ignore it: `zone, aisle, bay` reads `W-01-0007` as aisle 01, bay 7 |
| `layout.aisle_pitch` / `bay_pitch` | 3.6 m / 1.4 m | Distance between aisles; width of one bin position along the aisle |
| `carriers` | LTL 13:00, UPS 15:00, FedEx 16:30, pickup 17:00 | Cut-off and pack buffer per shipping agent code |
| `doors` | D1 in, D2 shared, D3 out | Dock doors |
| `wave_max_lines` | 60 | Lines per wave |
| `wave_group` | `carrier` | What waves are cut from: `carrier` or `customer`. Set from the Waves tab |
| `batch_max_orders` | 6 | Orders per pick walk |
| `shift_hours`, `utilisation` | 8, 0.85 | Roster capacity per operator |
| `picking_share` | 0.6 | Share of operators picking |
| `standards` | per kind | Minutes per line and per unit |
| `cartons` | S, M, L, pallet | Usable volume and weight limit |
| `counts_per_day` | 25 | Length of the daily count list |
| `cross_dock_window_days` | 1 | How long after arrival an order may ship |
| `history_days` | 60 | Window for pick history and adjustments |
| `staging_lead_minutes` | 60 | How long before an operation its components must be at the line |
| `plate_prefix` | `LP` | What license plate numbers start with |
| `gs1_company_prefix` | none | Seven to ten digits from GS1. With it, shipping plates are numbered with an SSCC-18 |

## Limits

- One location at a time.
- Warehouse shipments are created for sales orders only, not outbound transfers
  or purchase returns.
- Variants are not planned. Lots and serial numbers are scanned and
  registered, but not planned: Takt does not hold an order back because the
  only stock is an expired or blocked lot. Business Central refuses that when
  the pick is created.
- Receiving covers purchase orders, inbound transfers and sales returns. A
  sales return is not offered to orders as stock on its way (Orders,
  Cross-dock): nobody knows its condition until it is on the dock. Receiving
  more than the order has outstanding is refused, and so is a lot on a
  transfer that the other location did not ship.
- A receipt cannot be undone from Takt once posted.
- License plates are Takt's. Stock moved in Business Central without Takt
  leaves its plate behind; Takt reports that on the Plates tab and a count by
  plate puts it right. Plates are not used for production output or
  consumption yet, and a plate holds stock in base units of measure.
- Labels print from the browser or as a ZPL file; Takt does not send jobs to
  a printer itself.
- Package numbers are not handled.
- Where a line opens a case (breakbulk) and its lot is replaced, the case
  follows the new lot. Splitting such a line between two lots is not supported
  yet.
- Quantities are kept in base units of measure and shown in the unit the bin
  holds. Takt does not choose which unit to pick from; Business Central does
  when it creates the pick.
- A floating pick bin takes reserve bins until it holds its Maximum Cubage
  where the bin has one, otherwise the most of that item any one bin holds
  today. The last reserve bin still comes down whole.
- A shipment with one line waiting on a let-down is held whole, including the
  lines that could be picked now.
- Pallets and handling units are not tracked.
- Customer priority is not read from Business Central; orders rank by ship date.
- The demo clock is fixed at 08:30 on the current day.
