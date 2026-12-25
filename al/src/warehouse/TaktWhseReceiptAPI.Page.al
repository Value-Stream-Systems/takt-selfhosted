page 70039 "Takt Whse Receipt API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseReceipt';
    EntitySetName = 'taktWhseReceipts';
    SourceTable = "Warehouse Receipt Header";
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
                field(documentStatus; Rec."Document Status") { Editable = false; }
                field(postingDate; Rec."Posting Date") { Editable = false; }
                field(vendorShipmentNo; Rec."Vendor Shipment No.") { Editable = false; }
                field(assignedUserId; Rec."Assigned User ID") { Editable = false; }
                field(binCode; Rec."Bin Code") { Editable = false; }
                field(systemModifiedAt; Rec.SystemModifiedAt) { Editable = false; }
            }
        }
    }

    /// <summary>
    /// Post what was counted on the dock. lines is JSON:
    /// [{"line": 10000, "qtyBase": 24, "tracking": [{"lot": "L1", "serial": "", "expiry": "2027-06-01",
    /// "qtyBase": 24}]}]. Only the lines named are received, for the quantity given. Lot and
    /// serial numbers are written as item tracking on the purchase line, as the Item Tracking
    /// Lines page does, then the receipt is posted. Business Central creates the put-away.
    /// </summary>
    [ServiceEnabled]
    procedure postReceipt(var actionContext: WebServiceActionContext; lines: Text)
    var
        TaktWhseWriteback: Codeunit "Takt Whse. Writeback";
    begin
        TaktWhseWriteback.PostReceipt(Rec, lines);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Whse Receipt API");
        actionContext.SetResultCode(WebServiceActionResultCode::Updated);
    end;
}
