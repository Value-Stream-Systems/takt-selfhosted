page 70007 "Takt Reservation Entry API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktReservationEntry';
    EntitySetName = 'taktReservationEntries';
    SourceTable = "Reservation Entry";
    SourceTableView = where("Reservation Status" = const(Reservation));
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
                field(entryNo; Rec."Entry No.") { }
                field(positive; Rec.Positive) { }
                field(reservationStatus; Rec."Reservation Status") { }
                field(sourceType; Rec."Source Type") { }
                field(sourceSubtype; Rec."Source Subtype") { }
                field(sourceId; Rec."Source ID") { }
                field(sourceRefNo; Rec."Source Ref. No.") { }
                field(sourceProdOrderLine; Rec."Source Prod. Order Line") { }
                field(itemNo; Rec."Item No.") { }
                field(quantityBase; Rec."Quantity (Base)") { }
                field(shipmentDate; Rec."Shipment Date") { }
                field(expectedReceiptDate; Rec."Expected Receipt Date") { }
            }
        }
    }
}
