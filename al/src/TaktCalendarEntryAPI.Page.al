page 70002 "Takt Calendar Entry API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktCalendarEntry';
    EntitySetName = 'taktCalendarEntries';
    SourceTable = "Calendar Entry";
    SourceTableView = where("Capacity Type" = const("Work Center"));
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
                field(capacityType; Rec."Capacity Type") { }
                field(no; Rec."No.") { }
                field(date; Rec.Date) { }
                field(startingTime; Rec."Starting Time") { }
                field(endingTime; Rec."Ending Time") { }
                field(capacityEffective; Rec."Capacity (Effective)") { }
                field(capacityTotal; Rec."Capacity (Total)") { }
            }
        }
    }
}
