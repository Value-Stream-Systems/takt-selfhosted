page 70026 "Takt Whse Shipment API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseShipment';
    EntitySetName = 'taktWhseShipments';
    SourceTable = "Warehouse Shipment Header";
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
                field(no; Rec."No.") { Editable = false; }
                field(locationCode; Rec."Location Code") { Editable = false; }
                field(status; Rec.Status) { Editable = false; }
                field(documentStatus; Rec."Document Status") { Editable = false; }
                field(shippingAgentCode; Rec."Shipping Agent Code") { Editable = false; }
                field(shippingAgentServiceCode; Rec."Shipping Agent Service Code") { Editable = false; }
                field(shipmentDate; Rec."Shipment Date") { Editable = false; }
                field(postingDate; Rec."Posting Date") { Editable = false; }
                field(assignedUserId; Rec."Assigned User ID") { Editable = false; }
                field(binCode; Rec."Bin Code") { Editable = false; }
                field(externalDocumentNo; Rec."External Document No.") { Editable = false; }
                field(systemModifiedAt; Rec.SystemModifiedAt) { Editable = false; }
            }
        }
    }

    [ServiceEnabled]
    procedure createPick(var actionContext: WebServiceActionContext)
    var
        TaktWhseWriteback: Codeunit "Takt Whse. Writeback";
    begin
        TaktWhseWriteback.CreatePick(Rec);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Whse Shipment API");
        actionContext.AddEntityKey(Rec.FieldNo(SystemId), Rec.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Updated);
    end;

    /// <summary>
    /// Sandbox only: delete a warehouse shipment nothing has been picked or shipped on, so its
    /// sales orders can be released to the warehouse again in a different way.
    /// </summary>
    [ServiceEnabled]
    procedure deleteShipment(var actionContext: WebServiceActionContext)
    var
        TaktWhseWriteback: Codeunit "Takt Whse. Writeback";
    begin
        TaktWhseWriteback.DeleteShipment(Rec);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Whse Shipment API");
        actionContext.SetResultCode(WebServiceActionResultCode::Deleted);
    end;
}
