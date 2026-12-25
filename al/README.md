# Takt Connector (Business Central extension)

Per-tenant AL extension that publishes the custom API consumed by the Takt
scheduler, route `api/vss/takt/v1.0`, plus a validated write-back action.

## Entities (read-only)

| Entity set | Source |
|---|---|
| `taktWorkCenters` | Work Center (queue time, efficiency, capacity UoM) |
| `taktMachineCenters` | Machine Center (parallel-machine count per WC) |
| `taktCalendarEntries` | Calendar Entry (WC shop calendar windows) |
| `taktProductionOrders` | Production Order headers |
| `taktProdOrderLines` | Prod. Order Line (remaining qty, scrap %) |
| `taktProdOrderRoutingLines` | Prod. Order Routing Line (times, scrap, send-ahead) |
| `taktProdOrderComponents` | Prod. Order Component (material demand) |
| `taktReservationEntries` | Reservation Entry (order-to-order + sales pegging) |
| `taktItems` | Item (on-hand inventory, lead time calculation) |
| `taktSalesLines` | API query: open sales order lines + customer name |
| `taktPurchaseLines` | Purchase Line (inbound supply dates) |
| `taktCapacityLedgerEntries` | Capacity Ledger Entry (posted output/actuals) |
| `taktItemLedgerEntries` | Item Ledger Entry (posted consumption) |
| `taktPurchReceiptLines` | API query: receipt lines + header order date (lead-time actuals) |

### Warehouse (v1.0.0.10, Takt Warehouse)

1.0.0.9 published two entity sets as `taktWhseEntrys` and `taktWhseActivitys`;
1.0.0.10 gives them the names below, which is what Takt asks for.

1.0.0.20: `registerParts` registers a put-away that Business Central split
over several bins (the pick face up to its maximum, the rest to reserve: one
take line, several place lines) when the stock went somewhere else, such as a
whole pallet to one reserve bin. Takt names the take line once for each place
line; the quantities now add up on it instead of the last one winning. The
permission set gains *Item Category* (posting a receipt reads it). Where
Microsoft's **E-Documents** app is installed it hooks into posting too: give
the Takt application **E-Document - Basic** as well, or posting a receipt is
refused with *TableData E-Document Read*.

1.0.0.19 adds license plates. Takt Warehouse keeps them and mirrors them into
two tables of this extension, **Takt License Plate** and **Takt License Plate
Line**, through the `syncPlates` action. In Business Central they are the
pages *Takt License Plates* (list, card and lines), all read-only; the
permission set **Takt License Plates - View** lets a user see them.
`taktLicensePlates` and `taktLicensePlateLines` let Takt take the plates back
when its own store is empty. Nothing here touches inventory.

1.0.0.18 receives inbound transfers and sales returns as well as purchase
orders, and works with item tracking that is already on the line.
`taktWhseTransferLines`, `taktWhseReturnLines` and `taktWhseSourceTrackings`
are new, as is `createReceiptFrom` on a location; the item tracking code gains
its sales-inbound flags. `postReceipt` no longer refuses a line that has lot
or serial numbers entered in Business Central: it makes the line say what was
scanned (see the action table). The permission set adds Microsoft's
*Recievables Documents* and *Inventory Transfer* sets, Edit and Post, because
posting a warehouse receipt posts the return receipt or the transfer receipt
behind it.

1.0.0.17 completes the permission set for posting a receipt: Microsoft's
*Payables Documents - Edit* as well as *Post* (posting archives the order and
copies its comment lines), and the warehouse, item-tracking and ledger tables
the posting writes that those sets leave out.

1.0.0.16 adds receiving: `taktWhseReceipts` with the `postReceipt` action,
`createReceipt` on a location, more of the purchase line (description, unit,
header status, vendor name, quantity already on warehouse receipts) and of the
receipt line, and the receipt-side flags of the item tracking code. The
permission set now includes Microsoft's *Payables Documents - Post*, because
posting a warehouse receipt posts the purchase receipt.

1.0.0.15: `registerParts` removes the breakbulk lines a pick line no longer
needs once it has been taken from another bin or as whole cases. 1.0.0.14 left
them on the pick, still claiming the stock.

1.0.0.14 adds item tracking and registering in parts: `taktWhseItemTrackingCodes`,
`taktWhseLotBins` (warehouse entries added up per bin, item, lot and serial
number), `taktWhseLotInfos` and `taktWhseSerialInfos` (the Blocked flag),
`packageNo` and `expirationDate` on activity lines, and the `registerParts`
action. Takt works with an older connector too: tracking is then not read, and
a task done differently from its line cannot be registered until this version
is published.

1.0.0.13 leaves Assigned User ID blank on the shipments and picks Takt creates.
The standard reports put the calling user there, and a service account is not
a warehouse employee, so Business Central refused to create the pick.

1.0.0.12 adds shipment planning: `taktWhseSalesLines` (open sales order lines
with ship-to and how much is already on a warehouse shipment), `createShipment`
on a location, a `sandbox` flag on the location, and two delete actions that
only run in a sandbox.

1.0.0.11 widens the **Takt Conn** permission set so registering works: it now
includes Microsoft's *Warehouse Documents - Edit* and *Warehouse Documents -
Post* sets, plus warehouse comment lines, tracking specifications and put-away
requests. Other extensions that hook into warehouse posting need their own
permission set on the Takt application as well; with Insight Works installed
that is **IWORKS COMMON**.

| Entity set | Source | Writes |
|---|---|---|
| `taktWhseLocations` | Location (warehouse setup, staging bin codes, `sandbox`) | actions `createShipment`, `createReceipt`, `createReceiptFrom`, `syncPlates` |
| `taktWhseBinTypes` | Bin Type (receive / ship / put away / pick) | — |
| `taktWhseZones` | Zone | — |
| `taktWhseBins` | Bin | PATCH `binRanking` |
| `taktWhseBinContents` | Bin Content (quantity, pick quantity, min/max) | PATCH `fixed`, `minQty`, `maxQty`; action `createMovement` |
| `taktWhseItems` | Item (warehouse fields: base UoM, put-away template, counting period) | — |
| `taktWhseItemUnits` | Item Unit of Measure (cubage, weight) | — |
| `taktWhseSalesLines` | Sales Line (orders, items, outstanding) + header ship-to | — |
| `taktWhseShipments` | Warehouse Shipment Header | actions `createPick`, `deleteShipment` (sandbox only) |
| `taktWhseShipmentLines` | Warehouse Shipment Line (+ customer name) | — |
| `taktWhseReceipts` | Warehouse Receipt Header | action `postReceipt` |
| `taktWhseReceiptLines` | Warehouse Receipt Line | — |
| `taktWhseActivities` | Warehouse Activity Header (pick / put-away / movement) | actions `register`, `registerParts`, `deleteActivity` (sandbox only) |
| `taktWhseActivityLines` | Warehouse Activity Line (with lot, serial, package no. and expiration date) | PATCH `qtyToHandle` |
| `taktWhseItemTrackingCodes` | Item Tracking Code (lot / SN / package warehouse tracking, expiration rules) | — |
| `taktWhseLotBins` | Warehouse Entry, summed per bin, item, lot and serial number (query) | — |
| `taktWhseLotInfos`, `taktWhseSerialInfos` | Lot / Serial No. Information (`blocked`) | — |
| `taktWhseTransferLines` | Transfer Line, without the derived in-transit lines (`transferToCode`, `outstandingQtyBase`, `qtyInTransitBase`, header status) | — |
| `taktWhseReturnLines` | Sales Line of return orders with something outstanding | — |
| `taktWhseSourceTrackings` | Reservation Entry: positive entries that carry a lot or serial number (item tracking on purchase, sales return and transfer lines) | — |
| `taktLicensePlates` | Takt License Plate (the connector's own table: number, kind, status, bin, the plate it stands on, source document) | — |
| `taktLicensePlateLines` | Takt License Plate Line (item, lot, serial number, expiration date, quantity) | — |
| `taktWhseEntries` | Warehouse Entry (history) | — |
| `taktWhseEmployees` | Warehouse Employee | — |

`taktPurchaseLines` gained `locationCode` and `buyFromVendorNo`;
`taktProdOrderComponents` gained the base quantities, `locationCode`, `binCode`
and `dueDate`.

All entities expose `systemModifiedAt` where applicable, so clients can do
incremental pulls with `$filter=systemModifiedAt gt <timestamp>`.

## Write-back

`POST .../taktProductionOrders({systemId})/Microsoft.NAV.reschedule`
with body `{"newDueDate": "2026-01-31"}` — validates Due Date through
codeunit "Takt Writeback" (Firm Planned / Released orders only).

### Planner (1.0.0.21, 1.0.0.22)

Takt Planner reads `taktStockkeepingUnits` (how one location plans an item,
with `transferFromCode`), `taktItemStocks` (open item ledger entries summed by
item, location and lot, with the expiration date), the planning periods on
`taktItems` (`lotAccumulationPeriod`, `reschedulingPeriod`, `dampenerPeriod`,
`dampenerQuantity`, `overflowLevel`), `locationCode` on sales and production
order lines, and from 1.0.0.22 `useAsInTransit` on `taktWhseLocations`. What it
approves is written through these actions, all in codeunit "Takt Writeback":

| Action | What it does |
|---|---|
| `taktItems({id})/Microsoft.NAV.createProductionOrderAt` body `{"quantity": 20, "dueDate": "2027-03-15", "locationCode": "MAIN"}` | A Firm Planned production order, refreshed backward from the due date. The answer points at the order |
| `taktItems({id})/Microsoft.NAV.createPurchaseLine` body `{"vendorNo": "V00060", "quantity": 76, "expectedReceiptDate": "2027-01-27", "locationCode": "MAIN", "documentNo": ""}` | A line on `documentNo`, or on a new order for the vendor. A released order is reopened and released again |
| `taktItems({id})/Microsoft.NAV.createTransferOrder` body `{"fromLocation": "DC", "toLocation": "WEST", "quantity": 12, "shipmentDate": "2026-12-28"}` | A transfer order. The in-transit location comes from the transfer route, else it is the first one the company has |
| `taktPurchaseLines({id})/Microsoft.NAV.reschedule` body `{"newDate": "2027-01-11"}` | Expected Receipt Date |
| `taktPurchaseLines({id})/Microsoft.NAV.changeQuantity` body `{"newQuantity": 40}` | Quantity, never below what was received; a released order is reopened and released again |
| `taktPurchaseLines({id})/Microsoft.NAV.cancelRemaining` | Deletes a line nothing was received on, otherwise cuts it to what was. An order left with no line is deleted |
| `taktProductionOrders({id})/Microsoft.NAV.changeQuantity` body `{"newQuantity": 40}` | Planned and Firm Planned orders only: quantity, then the lines, routing and components are rebuilt |
| `taktProductionOrders({id})/Microsoft.NAV.cancelOrder` | Deletes a Planned or Firm Planned order |

Business Central ends a production order on a working day of the shop calendar
and derives the due date from that, so an order moved to a Monday can come back
due the Saturday before.

1.0.0.22 fixes three things found by running these against Business Central:
a new production order was scheduled to end on the day it was created, with
its components due in the past, whatever its due date; calling off the only
line of a released purchase order was refused with *There is nothing to
release*; and the application could not create a production order at all,
because the permission set did not reach the bill of material and routing
versions. The set now includes Microsoft's *Manufacturing Pr. Order - Edit*.

### Warehouse write-back

Codeunit "Takt Whse. Writeback" calls the standard objects, never the tables:

| Action | Standard object |
|---|---|
| `taktWhseLocations({id})/Microsoft.NAV.createShipment` body `{"sourceNos": "S-1001|S-1002"}` | Report "Get Source Documents" for each released sales order, all onto one warehouse shipment |
| `taktWhseShipments({id})/Microsoft.NAV.deleteShipment` | Sandbox only. Reopens and deletes a shipment with nothing picked or shipped and no open picks |
| `taktWhseActivities({id})/Microsoft.NAV.deleteActivity` | Sandbox only. Deletes the open activity, as Delete does on the page |
| `taktWhseShipments({id})/Microsoft.NAV.createPick` | Releases the shipment if open, then report "Whse.-Shipment - Create Pick" |
| `taktWhseActivities({id})/Microsoft.NAV.register` | Sets each breakbulk pair to open the units the confirmed pick lines need, then codeunit "Whse.-Activity-Register" for the lines with Qty. to Handle |
| `taktWhseLocations({id})/Microsoft.NAV.createReceipt` body `{"sourceNos": "106040|106041"}` | Report "Get Source Documents" for each released purchase order, all onto one warehouse receipt |
| `taktWhseLocations({id})/Microsoft.NAV.createReceiptFrom` body `{"sourceDocument": "transfer", "sourceNos": "TO-1042"}` | The same for an inbound transfer order (`transfer`, for what has been shipped) or a sales return order (`return`); `purchase` does what `createReceipt` does |
| `taktWhseReceipts({id})/Microsoft.NAV.postReceipt` body `{"lines": "[{\"line\":10000,\"qtyBase\":24,\"tracking\":[{\"lot\":\"L1\",\"serial\":\"\",\"expiry\":\"2027-06-01\",\"qtyBase\":24}]}]"}` | Qty. to Receive on the lines named and nowhere else; the item tracking of the source line made to say what was scanned (below); then codeunit "Whse.-Post Receipt" with commits suppressed, so the call posts whole or not at all |
| `taktWhseActivities({id})/Microsoft.NAV.registerParts` body `{"parts": "[{\"take\":10000,\"place\":20000,\"parts\":[{\"qtyBase\":12,\"bin\":\"\",\"toBin\":\"\",\"lot\":\"L2\",\"serial\":\"\",\"uom\":\"\"}]}]"}` | For work done differently from the lines. Each named line is cut into its parts with `SplitLine`; bin, lot, serial number and unit (`ChangeUOMCode`) are set on each part, blank meaning "as the line says"; breakbulk lines no longer needed in a bin are cut back; then `register` as above. Lines not named are not handled. One transaction |
| `taktWhseBinContents({id})/Microsoft.NAV.createMovement` body `{"toBinCode": "...", "quantity": 12}` | Movement worksheet line, then report "Whse.-Source - Create Document" |
| `taktWhseLocations({id})/Microsoft.NAV.syncPlates` body `{"plates": "[{\"no\":\"LP000001\",\"kind\":\"pallet\",\"status\":\"stored\",\"bin\":\"B-03-B2\",\"parent\":\"\",\"sourceType\":\"purchase\",\"sourceNo\":\"106040\",\"lines\":[{\"item\":\"1000\",\"lot\":\"\",\"serial\":\"\",\"expiry\":\"\",\"qtyBase\":48}]}]"}` | No standard object: each plate is written to Takt License Plate as given and its lines are replaced (codeunit "Takt Plate Sync"). Sending a plate twice changes nothing |

`createMovement` needs a movement worksheet name for the location (open the
Movement Worksheet page once).

**Item tracking on a receipt.** `tracking` must add up to `qtyBase` when it is
given. What happens to tracking already on the source line:

| Source line | A number scanned that is on the line | A number scanned that is not | Numbers on the line that were not scanned |
|---|---|---|---|
| Purchase order, sales return order | Qty. to Handle set to what was scanned | Added (codeunit "Create Reserv. Entry", surplus) | Qty. to Handle 0. Cut back, the last entered first, only as far as needed for the line not to hold more tracking than is outstanding (codeunit "Reservation Management", `DeleteReservEntries`, so a reservation against them is released properly) |
| Inbound transfer | Qty. to Handle set on the in-transit entries | Refused: the lots of a transfer were posted when it was shipped | Qty. to Handle 0; they stay in transit |

With no `tracking` given, tracking already on the line is used as it stands
when it adds up to `qtyBase`, and the call is refused when it does not: Business
Central cannot know which numbers arrived. A lot or serial number that already
exists in the item ledger keeps its expiration date; the date sent is used for
a new one. Posting resets Qty. to Handle on what remains, as it does after any
partial receipt.

## Setup

1. Publish the app to the environment (VS Code `AL: Publish`, or admin center).
2. Create an Entra app registration (client credentials), grant
   `Dynamics 365 Business Central / API.ReadWrite.All` (application) + admin consent.
3. In BC, open **Microsoft Entra Applications**, register the client id, grant the
   **Takt Conn** permission set (plus D365 BASIC).
4. Fill `BC_*` settings in the scheduler's `.env`.
