page 70021 "Takt Whse Bin Type API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseBinType';
    EntitySetName = 'taktWhseBinTypes';
    SourceTable = "Bin Type";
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
                field(code; Rec.Code) { }
                field(description; Rec.Description) { }
                field(receive; Rec.Receive) { }
                field(ship; Rec.Ship) { }
                field(putAway; Rec."Put Away") { }
                field(pick; Rec.Pick) { }
            }
        }
    }
}
