page 70022 "Takt Whse Zone API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseZone';
    EntitySetName = 'taktWhseZones';
    SourceTable = Zone;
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
                field(locationCode; Rec."Location Code") { }
                field(code; Rec.Code) { }
                field(description; Rec.Description) { }
                field(binTypeCode; Rec."Bin Type Code") { }
                field(warehouseClassCode; Rec."Warehouse Class Code") { }
                field(zoneRanking; Rec."Zone Ranking") { }
                field(crossDockBinZone; Rec."Cross-Dock Bin Zone") { }
            }
        }
    }
}
