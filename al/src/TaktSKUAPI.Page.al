/// <summary>
/// Stockkeeping units: an item's planning parameters at one location. Where a unit exists
/// Takt Planner plans that location from it instead of from the item card, and a unit
/// replenished by transfer says which location feeds it.
/// </summary>
page 70049 "Takt SKU API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktStockkeepingUnit';
    EntitySetName = 'taktStockkeepingUnits';
    SourceTable = "Stockkeeping Unit";
    DelayedInsert = true;
    ODataKeyFields = SystemId;
    InsertAllowed = false;
    ModifyAllowed = false;
    DeleteAllowed = false;
    Editable = false;

    layout
    {
        area(Content)
        {
            repeater(Group)
            {
                field(systemId; Rec.SystemId) { }
                field(itemNo; Rec."Item No.") { }
                field(locationCode; Rec."Location Code") { }
                field(variantCode; Rec."Variant Code") { }
                field(description; Rec.Description) { }
                field(inventory; Rec.Inventory) { }
                field(unitCost; Rec."Unit Cost") { }
                field(replenishmentSystem; Rec."Replenishment System") { }
                field(transferFromCode; Rec."Transfer-from Code") { }
                field(vendorNo; Rec."Vendor No.") { }
                field(leadTimeCalculation; Rec."Lead Time Calculation") { }
                field(routingNo; Rec."Routing No.") { }
                field(productionBOMNo; Rec."Production BOM No.") { }
                field(reorderingPolicy; Rec."Reordering Policy") { }
                field(reorderPoint; Rec."Reorder Point") { }
                field(reorderQuantity; Rec."Reorder Quantity") { }
                field(maximumInventory; Rec."Maximum Inventory") { }
                field(safetyStockQuantity; Rec."Safety Stock Quantity") { }
                field(safetyLeadTime; Rec."Safety Lead Time") { }
                field(minimumOrderQuantity; Rec."Minimum Order Quantity") { }
                field(maximumOrderQuantity; Rec."Maximum Order Quantity") { }
                field(orderMultiple; Rec."Order Multiple") { }
                field(lotAccumulationPeriod; Rec."Lot Accumulation Period") { }
                field(reschedulingPeriod; Rec."Rescheduling Period") { }
                field(dampenerPeriod; Rec."Dampener Period") { }
                field(dampenerQuantity; Rec."Dampener Quantity") { }
                field(overflowLevel; Rec."Overflow Level") { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }
}
