page 70024 "Takt Whse Bin Content API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseBinContent';
    EntitySetName = 'taktWhseBinContents';
    SourceTable = "Bin Content";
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
                field(binCode; Rec."Bin Code") { Editable = false; }
                field(itemNo; Rec."Item No.") { Editable = false; }
                field(variantCode; Rec."Variant Code") { Editable = false; }
                field(unitOfMeasureCode; Rec."Unit of Measure Code") { Editable = false; }
                field(qtyPerUnitOfMeasure; Rec."Qty. per Unit of Measure") { Editable = false; }
                field(zoneCode; Rec."Zone Code") { Editable = false; }
                field(binTypeCode; Rec."Bin Type Code") { Editable = false; }
                field(blockMovement; Rec."Block Movement") { Editable = false; }
                field(fixed; Rec.Fixed) { }
                field(default; Rec.Default) { Editable = false; }
                field(dedicated; Rec.Dedicated) { Editable = false; }
                field(minQty; Rec."Min. Qty.") { }
                field(maxQty; Rec."Max. Qty.") { }
                field(quantityBase; Rec."Quantity (Base)") { Editable = false; }
                field(pickQuantityBase; Rec."Pick Quantity (Base)") { Editable = false; }
                field(putAwayQuantityBase; Rec."Put-away Quantity (Base)") { Editable = false; }
                field(negAdjmtQtyBase; Rec."Negative Adjmt. Qty. (Base)") { Editable = false; }
                field(posAdjmtQtyBase; Rec."Positive Adjmt. Qty. (Base)") { Editable = false; }
                field(systemModifiedAt; Rec.SystemModifiedAt) { Editable = false; }
            }
        }
    }

    [ServiceEnabled]
    procedure createMovement(var actionContext: WebServiceActionContext; toBinCode: Code[20]; quantity: Decimal)
    var
        TaktWhseWriteback: Codeunit "Takt Whse. Writeback";
    begin
        TaktWhseWriteback.CreateMovement(Rec, toBinCode, quantity);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Whse Bin Content API");
        actionContext.AddEntityKey(Rec.FieldNo(SystemId), Rec.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Updated);
    end;
}
