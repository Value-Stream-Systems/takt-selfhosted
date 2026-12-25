page 70010 "Takt Purchase Line API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktPurchaseLine';
    EntitySetName = 'taktPurchaseLines';
    SourceTable = "Purchase Line";
    SourceTableView = where("Document Type" = const(Order), Type = const(Item));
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
                field(documentNo; Rec."Document No.") { }
                field(lineNo; Rec."Line No.") { }
                field(no; Rec."No.") { }
                field(description; Rec.Description) { }
                field(variantCode; Rec."Variant Code") { }
                field(unitOfMeasureCode; Rec."Unit of Measure Code") { }
                field(qtyPerUnitOfMeasure; Rec."Qty. per Unit of Measure") { }
                field(outstandingQuantity; Rec."Outstanding Quantity") { }
                field(outstandingQtyBase; Rec."Outstanding Qty. (Base)") { }
                field(whseOutstandingQtyBase; Rec."Whse. Outstanding Qty. (Base)") { }
                field(expectedReceiptDate; Rec."Expected Receipt Date") { }
                field(locationCode; Rec."Location Code") { }
                field(buyFromVendorNo; Rec."Buy-from Vendor No.") { }
                field(buyFromVendorName; PurchaseHeader."Buy-from Vendor Name") { }
                field(status; Status) { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }

    /// <summary>
    /// A new expected receipt date, as agreed with the vendor.
    /// </summary>
    [ServiceEnabled]
    procedure reschedule(var actionContext: WebServiceActionContext; newDate: Date)
    var
        TaktWriteback: Codeunit "Takt Writeback";
    begin
        TaktWriteback.ReschedulePurchLine(Rec, newDate);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Purchase Line API");
        actionContext.AddEntityKey(Rec.FieldNo(SystemId), Rec.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Updated);
    end;

    /// <summary>
    /// A new quantity for the line; never less than what has been received.
    /// </summary>
    [ServiceEnabled]
    procedure changeQuantity(var actionContext: WebServiceActionContext; newQuantity: Decimal)
    var
        TaktWriteback: Codeunit "Takt Writeback";
    begin
        TaktWriteback.ChangePurchLineQty(Rec, newQuantity);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Purchase Line API");
        actionContext.AddEntityKey(Rec.FieldNo(SystemId), Rec.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Updated);
    end;

    /// <summary>
    /// Calls off what is still to come: the line goes when nothing was received, otherwise
    /// its quantity drops to what was.
    /// </summary>
    [ServiceEnabled]
    procedure cancelRemaining(var actionContext: WebServiceActionContext)
    var
        TaktWriteback: Codeunit "Takt Writeback";
    begin
        TaktWriteback.CancelPurchLine(Rec);
        actionContext.SetResultCode(WebServiceActionResultCode::Deleted);
    end;

    trigger OnAfterGetRecord()
    begin
        if (PurchaseHeader."Document Type" <> Rec."Document Type") or (PurchaseHeader."No." <> Rec."Document No.") then
            if not PurchaseHeader.Get(Rec."Document Type", Rec."Document No.") then
                Clear(PurchaseHeader);
        Status := Format(PurchaseHeader.Status);
    end;

    var
        PurchaseHeader: Record "Purchase Header";
        Status: Text[30];
}
