page 70031 "Takt Whse Entry API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseEntry';
    EntitySetName = 'taktWhseEntries';
    SourceTable = "Warehouse Entry";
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
                field(registeringDate; Rec."Registering Date") { }
                field(locationCode; Rec."Location Code") { }
                field(zoneCode; Rec."Zone Code") { }
                field(binCode; Rec."Bin Code") { }
                field(itemNo; Rec."Item No.") { }
                field(variantCode; Rec."Variant Code") { }
                field(qtyBase; Rec."Qty. (Base)") { }
                field(entryType; Rec."Entry Type") { }
                field(whseDocumentType; Rec."Whse. Document Type") { }
                field(whseDocumentNo; Rec."Whse. Document No.") { }
                field(referenceDocument; Rec."Reference Document") { }
                field(referenceNo; Rec."Reference No.") { }
                field(sourceDocument; Rec."Source Document") { }
                field(sourceNo; Rec."Source No.") { }
                field(userId; Rec."User ID") { }
            }
        }
    }
}
