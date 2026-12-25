page 70042 "Takt Whse Source Tracking API"
{
    // Lot and serial numbers already entered on documents that bring stock in: a purchase line
    // someone filled in ahead of the delivery, a sales return line, or a transfer line whose
    // lots were posted when the other location shipped. The dock is shown these as what to
    // expect. For a transfer in transit the line is in sourceProdOrderLine and sourceRefNo is
    // the derived line Business Central keeps for the shipped quantity.
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseSourceTracking';
    EntitySetName = 'taktWhseSourceTrackings';
    SourceTable = "Reservation Entry";
    SourceTableView = where(Positive = const(true), "Item Tracking" = filter(<> None));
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
                field(sourceType; Rec."Source Type") { }
                field(sourceSubtype; SourceSubtype) { }
                field(sourceId; Rec."Source ID") { }
                field(sourceRefNo; Rec."Source Ref. No.") { }
                field(sourceProdOrderLine; Rec."Source Prod. Order Line") { }
                field(itemNo; Rec."Item No.") { }
                field(variantCode; Rec."Variant Code") { }
                field(locationCode; Rec."Location Code") { }
                field(lotNo; Rec."Lot No.") { }
                field(serialNo; Rec."Serial No.") { }
                field(packageNo; Rec."Package No.") { }
                field(expirationDate; Rec."Expiration Date") { }
                field(quantityBase; Rec."Quantity (Base)") { }
                field(qtyToHandleBase; Rec."Qty. to Handle (Base)") { }
                field(reservationStatus; Rec."Reservation Status") { }
            }
        }
    }

    trigger OnAfterGetRecord()
    begin
        SourceSubtype := Rec."Source Subtype";
    end;

    var
        SourceSubtype: Integer;
}
