page 70025 "Takt Whse Item Unit API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseItemUnit';
    EntitySetName = 'taktWhseItemUnits';
    SourceTable = "Item Unit of Measure";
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
                field(code; Rec.Code) { }
                field(qtyPerUnitOfMeasure; Rec."Qty. per Unit of Measure") { }
                field(length; Rec.Length) { }
                field(width; Rec.Width) { }
                field(height; Rec.Height) { }
                field(cubage; Rec.Cubage) { }
                field(weight; Rec.Weight) { }
            }
        }
    }
}
