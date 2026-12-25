page 70027 "Takt Whse Shipment Line API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseShipmentLine';
    EntitySetName = 'taktWhseShipmentLines';
    SourceTable = "Warehouse Shipment Line";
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
                field(lineNo; Rec."Line No.") { }
                field(sourceDocument; Rec."Source Document") { }
                field(sourceNo; Rec."Source No.") { }
                field(sourceLineNo; Rec."Source Line No.") { }
                field(locationCode; Rec."Location Code") { }
                field(itemNo; Rec."Item No.") { }
                field(variantCode; Rec."Variant Code") { }
                field(description; Rec.Description) { }
                field(binCode; Rec."Bin Code") { }
                field(unitOfMeasureCode; Rec."Unit of Measure Code") { }
                field(qtyBase; Rec."Qty. (Base)") { }
                field(qtyOutstandingBase; Rec."Qty. Outstanding (Base)") { }
                field(qtyPickedBase; Rec."Qty. Picked (Base)") { }
                field(qtyShippedBase; Rec."Qty. Shipped (Base)") { }
                field(pickQtyBase; Rec."Pick Qty. (Base)") { }
                field(dueDate; Rec."Due Date") { }
                field(shipmentDate; Rec."Shipment Date") { }
                field(destinationType; Rec."Destination Type") { }
                field(destinationNo; Rec."Destination No.") { }
                field(destinationName; DestinationName) { }
                field(shippingAdvice; Rec."Shipping Advice") { }
                field(completelyPicked; Rec."Completely Picked") { }
                field(cubage; Rec.Cubage) { }
                field(weight; Rec.Weight) { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }

    trigger OnAfterGetRecord()
    var
        Customer: Record Customer;
    begin
        DestinationName := '';
        if Rec."Destination Type" = Rec."Destination Type"::Customer then
            if Customer.Get(Rec."Destination No.") then
                DestinationName := Customer.Name;
    end;

    var
        DestinationName: Text[100];
}
