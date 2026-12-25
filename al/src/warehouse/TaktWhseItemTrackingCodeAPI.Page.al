page 70036 "Takt Whse Item Tracking API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseItemTrackingCode';
    EntitySetName = 'taktWhseItemTrackingCodes';
    SourceTable = "Item Tracking Code";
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
                field(description; Rec.Description) { }
                field(lotWarehouseTracking; Rec."Lot Warehouse Tracking") { }
                field(snWarehouseTracking; Rec."SN Warehouse Tracking") { }
                field(packageWarehouseTracking; Rec."Package Warehouse Tracking") { }
                field(useExpirationDates; Rec."Use Expiration Dates") { }
                field(strictExpirationPosting; Rec."Strict Expiration Posting") { }
                field(lotSpecificTracking; Rec."Lot Specific Tracking") { }
                field(snSpecificTracking; Rec."SN Specific Tracking") { }
                field(lotPurchaseInboundTracking; Rec."Lot Purchase Inbound Tracking") { }
                field(snPurchaseInboundTracking; Rec."SN Purchase Inbound Tracking") { }
                field(lotSalesInboundTracking; Rec."Lot Sales Inbound Tracking") { }
                field(snSalesInboundTracking; Rec."SN Sales Inbound Tracking") { }
                field(manExpirDateEntryReqd; Rec."Man. Expir. Date Entry Reqd.") { }
            }
        }
    }
}
