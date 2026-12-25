page 70006 "Takt Prod Order Comp API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktProdOrderComponent';
    EntitySetName = 'taktProdOrderComponents';
    SourceTable = "Prod. Order Component";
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
                field(prodOrderLineNo; Rec."Prod. Order Line No.") { }
                field(lineNo; Rec."Line No.") { }
                field(itemNo; Rec."Item No.") { }
                field(expectedQuantity; Rec."Expected Quantity") { }
                field(remainingQuantity; Rec."Remaining Quantity") { }
                field(remainingQtyBase; Rec."Remaining Qty. (Base)") { }
                field(expectedQtyBase; Rec."Expected Qty. (Base)") { }
                field(locationCode; Rec."Location Code") { }
                field(binCode; Rec."Bin Code") { }
                field(dueDate; Rec."Due Date") { }
                field(qtyPickedBase; Rec."Qty. Picked (Base)") { }
                field(pickQtyBase; Rec."Pick Qty. (Base)") { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }
}
