page 70000 "Takt Work Center API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWorkCenter';
    EntitySetName = 'taktWorkCenters';
    SourceTable = "Work Center";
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
                field(efficiency; Rec.Efficiency) { }
                field(unitOfMeasureCode; Rec."Unit of Measure Code") { }
                field(queueTime; Rec."Queue Time") { }
                field(queueTimeUnitOfMeasCode; Rec."Queue Time Unit of Meas. Code") { }
                field(workCenterGroupCode; Rec."Work Center Group Code") { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }
}
