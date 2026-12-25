page 70023 "Takt Whse Bin API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseBin';
    EntitySetName = 'taktWhseBins';
    SourceTable = Bin;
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
                field(locationCode; Rec."Location Code") { Editable = false; }
                field(code; Rec.Code) { Editable = false; }
                field(description; Rec.Description) { Editable = false; }
                field(zoneCode; Rec."Zone Code") { Editable = false; }
                field(binTypeCode; Rec."Bin Type Code") { Editable = false; }
                field(binRanking; Rec."Bin Ranking") { }
                field(maximumCubage; Rec."Maximum Cubage") { Editable = false; }
                field(maximumWeight; Rec."Maximum Weight") { Editable = false; }
                field(blockMovement; Rec."Block Movement") { Editable = false; }
                field(dedicated; Rec.Dedicated) { Editable = false; }
                field(crossDockBin; Rec."Cross-Dock Bin") { Editable = false; }
                field(warehouseClassCode; Rec."Warehouse Class Code") { Editable = false; }
                field(specialEquipmentCode; Rec."Special Equipment Code") { Editable = false; }
                field(empty; Rec.Empty) { Editable = false; }
                field(systemModifiedAt; Rec.SystemModifiedAt) { Editable = false; }
            }
        }
    }
}
