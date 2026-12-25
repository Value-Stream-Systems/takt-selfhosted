page 70001 "Takt Machine Center API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktMachineCenter';
    EntitySetName = 'taktMachineCenters';
    SourceTable = "Machine Center";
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
                field(name; Rec.Name) { }
                field(workCenterNo; Rec."Work Center No.") { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }
}
