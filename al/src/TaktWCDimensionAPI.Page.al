page 70017 "Takt WC Dimension API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWorkCenterDimension';
    EntitySetName = 'taktWorkCenterDimensions';
    SourceTable = "Default Dimension";
    SourceTableView = where("Table ID" = const(Database::"Work Center"));
    DelayedInsert = true;
    ODataKeyFields = SystemId;
    InsertAllowed = false;
    ModifyAllowed = false;
    DeleteAllowed = false;
    Editable = false;
    Extensible = false;

    layout
    {
        area(Content)
        {
            repeater(records)
            {
                field(systemId; Rec.SystemId) { }
                field(no; Rec."No.") { }
                field(dimensionCode; Rec."Dimension Code") { }
                field(dimensionValueCode; Rec."Dimension Value Code") { }
            }
        }
    }
}
