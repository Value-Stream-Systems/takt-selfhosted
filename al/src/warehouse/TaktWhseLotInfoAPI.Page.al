page 70037 "Takt Whse Lot Info API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseLotInfo';
    EntitySetName = 'taktWhseLotInfos';
    SourceTable = "Lot No. Information";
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
                field(lotNo; Rec."Lot No.") { }
                field(blocked; Rec.Blocked) { }
            }
        }
    }
}
