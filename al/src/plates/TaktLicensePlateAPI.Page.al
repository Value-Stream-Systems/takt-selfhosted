page 70046 "Takt License Plate API"
{
    // Read back by Takt when its own store has no plates (a new or restored instance).
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktLicensePlate';
    EntitySetName = 'taktLicensePlates';
    SourceTable = "Takt License Plate";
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
                field(locationCode; Rec."Location Code") { }
                field(binCode; Rec."Bin Code") { }
                field(kind; Rec.Kind) { }
                field(status; Rec.Status) { }
                field(parentNo; Rec."Parent No.") { }
                field(sourceType; Rec."Source Type") { }
                field(sourceNo; Rec."Source No.") { }
                field(createdBy; Rec."Created By") { }
                field(createdAt; Rec."Created At") { }
                field(updatedAt; Rec."Updated At") { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }
}
