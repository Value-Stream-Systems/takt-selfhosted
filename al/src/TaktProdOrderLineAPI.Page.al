page 70004 "Takt Prod Order Line API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktProdOrderLine';
    EntitySetName = 'taktProdOrderLines';
    SourceTable = "Prod. Order Line";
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
                field(status; Rec.Status) { }
                field(prodOrderNo; Rec."Prod. Order No.") { }
                field(lineNo; Rec."Line No.") { }
                field(itemNo; Rec."Item No.") { }
                field(quantity; Rec.Quantity) { }
                field(remainingQuantity; Rec."Remaining Quantity") { }
                field(finishedQuantity; Rec."Finished Quantity") { }
                field(scrapPct; Rec."Scrap %") { }
                field(dueDate; Rec."Due Date") { }
                field(locationCode; Rec."Location Code") { }
                field(startingDate; Rec."Starting Date") { }
                field(endingDate; Rec."Ending Date") { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }
}
