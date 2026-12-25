page 70003 "Takt Production Order API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktProductionOrder';
    EntitySetName = 'taktProductionOrders';
    SourceTable = "Production Order";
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
                field(status; Rec.Status) { Editable = false; }
                field(no; Rec."No.") { Editable = false; }
                field(description; Rec.Description) { Editable = false; }
                field(sourceNo; Rec."Source No.") { Editable = false; }
                field(dueDate; Rec."Due Date") { Editable = false; }
                field(locationCode; Rec."Location Code") { Editable = false; }
                field(quantity; Rec.Quantity) { Editable = false; }
                field(startingDate; Rec."Starting Date") { Editable = false; }
                field(endingDate; Rec."Ending Date") { Editable = false; }
                field(systemModifiedAt; Rec.SystemModifiedAt) { Editable = false; }
            }
        }
    }

    [ServiceEnabled]
    procedure reschedule(var actionContext: WebServiceActionContext; newDueDate: Date)
    var
        TaktWriteback: Codeunit "Takt Writeback";
    begin
        TaktWriteback.RescheduleProdOrder(Rec, newDueDate);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Production Order API");
        actionContext.AddEntityKey(Rec.FieldNo(SystemId), Rec.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Updated);
    end;

    /// <summary>
    /// A new quantity for an order that has not been released to the floor.
    /// </summary>
    [ServiceEnabled]
    procedure changeQuantity(var actionContext: WebServiceActionContext; newQuantity: Decimal)
    var
        TaktWriteback: Codeunit "Takt Writeback";
    begin
        TaktWriteback.ChangeProdOrderQty(Rec, newQuantity);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Production Order API");
        actionContext.AddEntityKey(Rec.FieldNo(SystemId), Rec.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Updated);
    end;

    /// <summary>
    /// Deletes an order that has not been released to the floor.
    /// </summary>
    [ServiceEnabled]
    procedure cancelOrder(var actionContext: WebServiceActionContext)
    var
        TaktWriteback: Codeunit "Takt Writeback";
    begin
        TaktWriteback.CancelProdOrder(Rec);
        actionContext.SetResultCode(WebServiceActionResultCode::Deleted);
    end;

    [ServiceEnabled]
    procedure postOutput(var actionContext: WebServiceActionContext; operationNo: Code[10]; outputQuantity: Decimal; scrapQuantity: Decimal; runMinutes: Decimal)
    var
        TaktWriteback: Codeunit "Takt Writeback";
    begin
        TaktWriteback.PostOutput(Rec, operationNo, outputQuantity, scrapQuantity, runMinutes);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Production Order API");
        actionContext.AddEntityKey(Rec.FieldNo(SystemId), Rec.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Updated);
    end;
}
