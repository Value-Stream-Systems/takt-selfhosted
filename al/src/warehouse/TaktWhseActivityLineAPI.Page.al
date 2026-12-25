page 70030 "Takt Whse Activity Line API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseActivityLine';
    EntitySetName = 'taktWhseActivityLines';
    SourceTable = "Warehouse Activity Line";
    DelayedInsert = true;
    ODataKeyFields = SystemId;
    InsertAllowed = false;
    DeleteAllowed = false;
    Extensible = false;

    layout
    {
        area(Content)
        {
            repeater(records)
            {
                field(systemId; Rec.SystemId) { Editable = false; }
                field(activityType; Rec."Activity Type") { Editable = false; }
                field(no; Rec."No.") { Editable = false; }
                field(lineNo; Rec."Line No.") { Editable = false; }
                field(actionType; Rec."Action Type") { Editable = false; }
                field(sourceDocument; Rec."Source Document") { Editable = false; }
                field(sourceNo; Rec."Source No.") { Editable = false; }
                field(sourceLineNo; Rec."Source Line No.") { Editable = false; }
                field(locationCode; Rec."Location Code") { Editable = false; }
                field(itemNo; Rec."Item No.") { Editable = false; }
                field(variantCode; Rec."Variant Code") { Editable = false; }
                field(description; Rec.Description) { Editable = false; }
                field(binCode; Rec."Bin Code") { Editable = false; }
                field(zoneCode; Rec."Zone Code") { Editable = false; }
                field(unitOfMeasureCode; Rec."Unit of Measure Code") { Editable = false; }
                field(qtyPerUnitOfMeasure; Rec."Qty. per Unit of Measure") { Editable = false; }
                field(qtyBase; Rec."Qty. (Base)") { Editable = false; }
                field(qtyOutstanding; Rec."Qty. Outstanding") { Editable = false; }
                field(qtyOutstandingBase; Rec."Qty. Outstanding (Base)") { Editable = false; }
                field(qtyToHandle; Rec."Qty. to Handle") { }
                field(qtyHandledBase; Rec."Qty. Handled (Base)") { Editable = false; }
                field(dueDate; Rec."Due Date") { Editable = false; }
                field(whseDocumentType; Rec."Whse. Document Type") { Editable = false; }
                field(whseDocumentNo; Rec."Whse. Document No.") { Editable = false; }
                field(whseDocumentLineNo; Rec."Whse. Document Line No.") { Editable = false; }
                field(breakbulkNo; Rec."Breakbulk No.") { Editable = false; }
                field(lotNo; Rec."Lot No.") { Editable = false; }
                field(serialNo; Rec."Serial No.") { Editable = false; }
                field(packageNo; Rec."Package No.") { Editable = false; }
                field(expirationDate; Rec."Expiration Date") { Editable = false; }
                field(systemModifiedAt; Rec.SystemModifiedAt) { Editable = false; }
            }
        }
    }
}
