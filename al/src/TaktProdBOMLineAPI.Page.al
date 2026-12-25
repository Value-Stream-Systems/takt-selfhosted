page 70015 "Takt Prod BOM Line API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktProdBOMLine';
    EntitySetName = 'taktProdBOMLines';
    SourceTable = "Production BOM Line";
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
                field(productionBOMNo; Rec."Production BOM No.") { }
                field(versionCode; Rec."Version Code") { }
                field(lineNo; Rec."Line No.") { }
                field(type; Rec.Type) { }
                field(no; Rec."No.") { }
                field(description; Rec.Description) { }
                field(quantityPer; Rec."Quantity per") { }
                field(unitOfMeasureCode; Rec."Unit of Measure Code") { }
                field(scrapPct; Rec."Scrap %") { }
            }
        }
    }
}
