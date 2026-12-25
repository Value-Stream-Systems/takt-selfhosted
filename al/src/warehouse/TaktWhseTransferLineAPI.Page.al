page 70040 "Takt Whse Transfer Line API"
{
    // Transfer order lines still to arrive. What has been shipped and not yet received is in
    // transit, and that is what a warehouse receipt can receive. The derived lines Business
    // Central keeps for the in-transit quantity are left out: they repeat the line they hang on.
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseTransferLine';
    EntitySetName = 'taktWhseTransferLines';
    SourceTable = "Transfer Line";
    SourceTableView = where("Derived From Line No." = const(0));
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
                field(itemNo; Rec."Item No.") { }
                field(variantCode; Rec."Variant Code") { }
                field(description; Rec.Description) { }
                field(unitOfMeasureCode; Rec."Unit of Measure Code") { }
                field(qtyPerUnitOfMeasure; Rec."Qty. per Unit of Measure") { }
                field(transferFromCode; Rec."Transfer-from Code") { }
                field(transferFromName; TransferHeader."Transfer-from Name") { }
                field(transferToCode; Rec."Transfer-to Code") { }
                field(outstandingQtyBase; Rec."Outstanding Qty. (Base)") { }
                field(qtyInTransitBase; Rec."Qty. in Transit (Base)") { }
                field(qtyShippedBase; Rec."Qty. Shipped (Base)") { }
                field(qtyReceivedBase; Rec."Qty. Received (Base)") { }
                field(whseInbndOtsdgQtyBase; Rec."Whse. Inbnd. Otsdg. Qty (Base)") { }
                field(receiptDate; Rec."Receipt Date") { }
                field(shipmentDate; Rec."Shipment Date") { }
                field(status; Status) { }
                field(externalDocumentNo; TransferHeader."External Document No.") { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }

    trigger OnAfterGetRecord()
    begin
        if TransferHeader."No." <> Rec."Document No." then
            if not TransferHeader.Get(Rec."Document No.") then
                Clear(TransferHeader);
        Status := Format(TransferHeader.Status);
    end;

    var
        TransferHeader: Record "Transfer Header";
        Status: Text[30];
}
