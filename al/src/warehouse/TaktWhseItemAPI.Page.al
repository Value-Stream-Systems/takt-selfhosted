page 70033 "Takt Whse Item API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseItem';
    EntitySetName = 'taktWhseItems';
    SourceTable = Item;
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
                field(description; Rec.Description) { }
                field(baseUnitOfMeasure; Rec."Base Unit of Measure") { }
                field(unitCost; Rec."Unit Cost") { }
                field(putAwayTemplateCode; Rec."Put-away Template Code") { }
                field(physInvtCountingPeriodCode; Rec."Phys Invt Counting Period Code") { }
                field(lastCountingPeriodUpdate; Rec."Last Counting Period Update") { }
                field(warehouseClassCode; Rec."Warehouse Class Code") { }
                field(itemTrackingCode; Rec."Item Tracking Code") { }
                field(blocked; Rec.Blocked) { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }
}
