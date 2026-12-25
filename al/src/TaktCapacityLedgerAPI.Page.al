page 70011 "Takt Capacity Ledger API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktCapacityLedgerEntry';
    EntitySetName = 'taktCapacityLedgerEntries';
    SourceTable = "Capacity Ledger Entry";
    SourceTableView = where("Order Type" = const(Production));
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
            repeater(records)
            {
                field(systemId; Rec.SystemId) { }
                field(entryNo; Rec."Entry No.") { }
                field(orderNo; Rec."Order No.") { }
                field(operationNo; Rec."Operation No.") { }
                field(workCenterNo; Rec."Work Center No.") { }
                field(itemNo; Rec."Item No.") { }
                field(setupTime; Rec."Setup Time") { }
                field(runTime; Rec."Run Time") { }
                field(capUnitOfMeasureCode; Rec."Cap. Unit of Measure Code") { }
                field(outputQuantity; Rec."Output Quantity") { }
                field(scrapQuantity; Rec."Scrap Quantity") { }
                field(postingDate; Rec."Posting Date") { }
            }
        }
    }
}
