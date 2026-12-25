page 70008 "Takt Item API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktItem';
    EntitySetName = 'taktItems';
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
                field(leadTimeCalculation; Rec."Lead Time Calculation") { }
                field(inventory; Rec.Inventory) { }
                field(routingNo; Rec."Routing No.") { }
                field(productionBOMNo; Rec."Production BOM No.") { }
                field(unitCost; Rec."Unit Cost") { }
                field(replenishmentSystem; Rec."Replenishment System") { }
                field(manufacturingPolicy; Rec."Manufacturing Policy") { }
                field(reorderingPolicy; Rec."Reordering Policy") { }
                field(reorderPoint; Rec."Reorder Point") { }
                field(reorderQuantity; Rec."Reorder Quantity") { }
                field(maximumInventory; Rec."Maximum Inventory") { }
                field(safetyStockQuantity; Rec."Safety Stock Quantity") { }
                field(safetyLeadTime; Rec."Safety Lead Time") { }
                field(minimumOrderQuantity; Rec."Minimum Order Quantity") { }
                field(maximumOrderQuantity; Rec."Maximum Order Quantity") { }
                field(orderMultiple; Rec."Order Multiple") { }
                field(vendorNo; Rec."Vendor No.") { }
                field(lotAccumulationPeriod; Rec."Lot Accumulation Period") { }
                field(reschedulingPeriod; Rec."Rescheduling Period") { }
                field(dampenerPeriod; Rec."Dampener Period") { }
                field(dampenerQuantity; Rec."Dampener Quantity") { }
                field(overflowLevel; Rec."Overflow Level") { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }

    [ServiceEnabled]
    procedure createProductionOrder(var actionContext: WebServiceActionContext; quantity: Decimal; dueDate: Date)
    var
        TaktWriteback: Codeunit "Takt Writeback";
    begin
        TaktWriteback.CreateProdOrderForItem(Rec, quantity, dueDate);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Item API");
        actionContext.AddEntityKey(Rec.FieldNo(SystemId), Rec.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Updated);
    end;

    /// <summary>
    /// A Firm Planned production order at a location. The answer points at the new order.
    /// </summary>
    [ServiceEnabled]
    procedure createProductionOrderAt(var actionContext: WebServiceActionContext; quantity: Decimal; dueDate: Date; locationCode: Code[10])
    var
        ProdOrder: Record "Production Order";
        TaktWriteback: Codeunit "Takt Writeback";
    begin
        ProdOrder.Get(ProdOrder.Status::"Firm Planned", TaktWriteback.CreateProdOrderAt(Rec, quantity, dueDate, locationCode));
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Production Order API");
        actionContext.AddEntityKey(ProdOrder.FieldNo(SystemId), ProdOrder.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Created);
    end;

    /// <summary>
    /// A purchase order line for this item: on documentNo when it is given, otherwise on a
    /// new order for the vendor. The answer points at the new line.
    /// </summary>
    [ServiceEnabled]
    procedure createPurchaseLine(var actionContext: WebServiceActionContext; vendorNo: Code[20]; quantity: Decimal; expectedReceiptDate: Date; locationCode: Code[10]; documentNo: Code[20])
    var
        PurchLine: Record "Purchase Line";
        TaktWriteback: Codeunit "Takt Writeback";
    begin
        TaktWriteback.CreatePurchLine(Rec, vendorNo, quantity, expectedReceiptDate, locationCode, documentNo, PurchLine);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Purchase Line API");
        actionContext.AddEntityKey(PurchLine.FieldNo(SystemId), PurchLine.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Created);
    end;

    /// <summary>
    /// A transfer order for this item between two locations. The answer points at its line.
    /// </summary>
    [ServiceEnabled]
    procedure createTransferOrder(var actionContext: WebServiceActionContext; fromLocation: Code[10]; toLocation: Code[10]; quantity: Decimal; shipmentDate: Date)
    var
        TransferLine: Record "Transfer Line";
        TaktWriteback: Codeunit "Takt Writeback";
    begin
        TaktWriteback.CreateTransferOrder(Rec, fromLocation, toLocation, quantity, shipmentDate, TransferLine);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Whse Transfer Line API");
        actionContext.AddEntityKey(TransferLine.FieldNo(SystemId), TransferLine.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Created);
    end;
}
