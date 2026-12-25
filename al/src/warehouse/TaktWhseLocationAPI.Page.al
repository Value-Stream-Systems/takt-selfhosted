page 70020 "Takt Whse Location API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseLocation';
    EntitySetName = 'taktWhseLocations';
    SourceTable = Location;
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
                field(code; Rec.Code) { }
                field(name; Rec.Name) { }
                field(useAsInTransit; Rec."Use As In-Transit") { }
                field(directedPutAwayAndPick; Rec."Directed Put-away and Pick") { }
                field(binMandatory; Rec."Bin Mandatory") { }
                field(requireReceive; Rec."Require Receive") { }
                field(requireShipment; Rec."Require Shipment") { }
                field(requirePutAway; Rec."Require Put-away") { }
                field(requirePick; Rec."Require Pick") { }
                field(receiptBinCode; Rec."Receipt Bin Code") { }
                field(shipmentBinCode; Rec."Shipment Bin Code") { }
                field(adjustmentBinCode; Rec."Adjustment Bin Code") { }
                field(crossDockBinCode; Rec."Cross-Dock Bin Code") { }
                field(toProductionBinCode; Rec."To-Production Bin Code") { }
                field(fromProductionBinCode; Rec."From-Production Bin Code") { }
                field(openShopFloorBinCode; Rec."Open Shop Floor Bin Code") { }
                field(useCrossDocking; Rec."Use Cross-Docking") { }
                field(allowBreakbulk; Rec."Allow Breakbulk") { }
                field(binCapacityPolicy; Rec."Bin Capacity Policy") { }
                field(putAwayTemplateCode; Rec."Put-away Template Code") { }
                field(pickAccordingToFEFO; Rec."Pick According to FEFO") { }
                field(usePutAwayWorksheet; Rec."Use Put-away Worksheet") { }
                field(alwaysCreatePickLine; Rec."Always Create Pick Line") { }
                field(sandbox; Sandbox) { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }

    /// <summary>
    /// One warehouse shipment for the released sales orders named in sourceNos ('S-1001|S-1002').
    /// </summary>
    [ServiceEnabled]
    procedure createShipment(var actionContext: WebServiceActionContext; sourceNos: Text)
    var
        WhseShptHeader: Record "Warehouse Shipment Header";
        TaktWhseWriteback: Codeunit "Takt Whse. Writeback";
    begin
        TaktWhseWriteback.CreateShipment(Rec, sourceNos, WhseShptHeader);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Whse Shipment API");
        actionContext.AddEntityKey(WhseShptHeader.FieldNo(SystemId), WhseShptHeader.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Created);
    end;

    /// <summary>
    /// One warehouse receipt for one or more released purchase orders ("106040|106041"), as Get
    /// Source Documents does from the Warehouse Receipt page.
    /// </summary>
    [ServiceEnabled]
    procedure createReceipt(var actionContext: WebServiceActionContext; sourceNos: Text)
    var
        WhseRcptHeader: Record "Warehouse Receipt Header";
        TaktWhseWriteback: Codeunit "Takt Whse. Writeback";
    begin
        TaktWhseWriteback.CreateReceipt(Rec, sourceNos, WhseRcptHeader);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Whse Receipt API");
        actionContext.AddEntityKey(WhseRcptHeader.FieldNo(SystemId), WhseRcptHeader.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Created);
    end;

    /// <summary>
    /// The same for an inbound transfer order (sourceDocument 'transfer') or a sales return
    /// order ('return'); 'purchase' does what createReceipt does.
    /// </summary>
    [ServiceEnabled]
    procedure createReceiptFrom(var actionContext: WebServiceActionContext; sourceDocument: Text; sourceNos: Text)
    var
        WhseRcptHeader: Record "Warehouse Receipt Header";
        TaktWhseWriteback: Codeunit "Takt Whse. Writeback";
    begin
        TaktWhseWriteback.CreateReceiptFrom(Rec, sourceDocument, sourceNos, WhseRcptHeader);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Whse Receipt API");
        actionContext.AddEntityKey(WhseRcptHeader.FieldNo(SystemId), WhseRcptHeader.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Created);
    end;

    /// <summary>
    /// Mirror license plates from Takt Warehouse: a JSON array of plates, each with its lines.
    /// A plate is written as given and its lines replaced. Nothing in inventory changes.
    /// </summary>
    [ServiceEnabled]
    procedure syncPlates(var actionContext: WebServiceActionContext; plates: Text)
    var
        TaktPlateSync: Codeunit "Takt Plate Sync";
    begin
        TaktPlateSync.SyncPlates(Rec, plates);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Whse Location API");
        actionContext.AddEntityKey(Rec.FieldNo(SystemId), Rec.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Updated);
    end;

    trigger OnOpenPage()
    var
        EnvironmentInformation: Codeunit "Environment Information";
    begin
        Sandbox := EnvironmentInformation.IsSandbox();
    end;

    var
        Sandbox: Boolean;
}
