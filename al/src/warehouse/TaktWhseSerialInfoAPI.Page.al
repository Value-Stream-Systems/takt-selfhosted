page 70038 "Takt Whse Serial Info API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseSerialInfo';
    EntitySetName = 'taktWhseSerialInfos';
    SourceTable = "Serial No. Information";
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
                field(itemNo; Rec."Item No.") { }
                field(variantCode; Rec."Variant Code") { }
                field(serialNo; Rec."Serial No.") { }
                field(blocked; Rec.Blocked) { }
            }
        }
    }
}
