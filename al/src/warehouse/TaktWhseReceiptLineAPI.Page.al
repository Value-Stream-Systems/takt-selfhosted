page 70028 "Takt Whse Receipt Line API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseReceiptLine';
    EntitySetName = 'taktWhseReceiptLines';
    SourceTable = "Warehouse Receipt Line";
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
                field(no; Rec."No.") { }
                field(lineNo; Rec."Line No.") { }
                field(sourceDocument; Rec."Source Document") { }
                field(sourceNo; Rec."Source No.") { }
                field(sourceLineNo; Rec."Source Line No.") { }
                field(locationCode; Rec."Location Code") { }
                field(itemNo; Rec."Item No.") { }
                field(variantCode; Rec."Variant Code") { }
                field(description; Rec.Description) { }
                field(binCode; Rec."Bin Code") { }
                field(unitOfMeasureCode; Rec."Unit of Measure Code") { }
                field(qtyPerUnitOfMeasure; Rec."Qty. per Unit of Measure") { }
                field(qtyOutstanding; Rec."Qty. Outstanding") { }
                field(qtyToReceive; Rec."Qty. to Receive") { }
                field(qtyBase; Rec."Qty. (Base)") { }
                field(qtyOutstandingBase; Rec."Qty. Outstanding (Base)") { }
                field(qtyReceivedBase; Rec."Qty. Received (Base)") { }
                field(dueDate; Rec."Due Date") { }
                field(qtyToCrossDockBase; Rec."Qty. to Cross-Dock (Base)") { }
                field(crossDockBinCode; Rec."Cross-Dock Bin Code") { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }
}
