page 70012 "Takt Item Ledger API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktItemLedgerEntry';
    EntitySetName = 'taktItemLedgerEntries';
    SourceTable = "Item Ledger Entry";
    SourceTableView = where("Entry Type" = const(Consumption), "Order Type" = const(Production));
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
                field(entryType; Rec."Entry Type") { }
                field(orderNo; Rec."Order No.") { }
                field(itemNo; Rec."Item No.") { }
                field(quantity; Rec.Quantity) { }
                field(postingDate; Rec."Posting Date") { }
            }
        }
    }
}
