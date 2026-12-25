page 70034 "Takt Whse Sales Line API"
{
    // Open sales order lines with the order's ship-to, and how much of each line is already on a
    // warehouse shipment. What is not yet on one is what a planner can still release to the warehouse.
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseSalesLine';
    EntitySetName = 'taktWhseSalesLines';
    SourceTable = "Sales Line";
    SourceTableView = where("Document Type" = const(Order), Type = const(Item), "Outstanding Quantity" = filter(> 0));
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
                field(itemNo; Rec."No.") { }
                field(variantCode; Rec."Variant Code") { }
                field(description; Rec.Description) { }
                field(locationCode; Rec."Location Code") { }
                field(unitOfMeasureCode; Rec."Unit of Measure Code") { }
                field(qtyPerUnitOfMeasure; Rec."Qty. per Unit of Measure") { }
                field(outstandingQtyBase; Rec."Outstanding Qty. (Base)") { }
                field(whseOutstandingQtyBase; Rec."Whse. Outstanding Qty. (Base)") { }
                field(outstandingAmountLCY; Rec."Outstanding Amount (LCY)") { }
                field(shipmentDate; Rec."Shipment Date") { }
                field(status; Status) { }
                field(sellToCustomerNo; SalesHeader."Sell-to Customer No.") { }
                field(sellToCustomerName; SalesHeader."Sell-to Customer Name") { }
                field(shipToCode; SalesHeader."Ship-to Code") { }
                field(shipToName; SalesHeader."Ship-to Name") { }
                field(shipToCity; SalesHeader."Ship-to City") { }
                field(shipToCounty; SalesHeader."Ship-to County") { }
                field(shipToPostCode; SalesHeader."Ship-to Post Code") { }
                field(shippingAgentCode; SalesHeader."Shipping Agent Code") { }
                field(shippingAdvice; SalesHeader."Shipping Advice") { }
                field(externalDocumentNo; SalesHeader."External Document No.") { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }

    trigger OnAfterGetRecord()
    begin
        if (SalesHeader."Document Type" <> Rec."Document Type") or (SalesHeader."No." <> Rec."Document No.") then
            if not SalesHeader.Get(Rec."Document Type", Rec."Document No.") then
                Clear(SalesHeader);
        Status := Format(SalesHeader.Status);
    end;

    var
        SalesHeader: Record "Sales Header";
        Status: Text[30];
}
