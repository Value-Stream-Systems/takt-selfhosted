page 70032 "Takt Whse Employee API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseEmployee';
    EntitySetName = 'taktWhseEmployees';
    SourceTable = "Warehouse Employee";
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
                field(userId; Rec."User ID") { }
                field(locationCode; Rec."Location Code") { }
                field(default; Rec.Default) { }
            }
        }
    }
}
