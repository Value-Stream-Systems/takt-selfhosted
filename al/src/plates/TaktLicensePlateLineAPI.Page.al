page 70047 "Takt License Plate Line API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktLicensePlateLine';
    EntitySetName = 'taktLicensePlateLines';
    SourceTable = "Takt License Plate Line";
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
                field(plateNo; Rec."Plate No.") { }
                field(lineNo; Rec."Line No.") { }
                field(itemNo; Rec."Item No.") { }
                field(lotNo; Rec."Lot No.") { }
                field(serialNo; Rec."Serial No.") { }
                field(expirationDate; Rec."Expiration Date") { }
                field(quantityBase; Rec."Quantity (Base)") { }
            }
        }
    }
}
