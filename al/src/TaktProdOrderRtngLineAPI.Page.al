page 70005 "Takt Prod Order Rtng Line API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktProdOrderRoutingLine';
    EntitySetName = 'taktProdOrderRoutingLines';
    SourceTable = "Prod. Order Routing Line";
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
                field(status; Rec.Status) { }
                field(prodOrderNo; Rec."Prod. Order No.") { }
                field(routingNo; Rec."Routing No.") { }
                field(operationNo; Rec."Operation No.") { }
                field(type; Rec.Type) { }
                field(no; Rec."No.") { }
                field(description; Rec.Description) { }
                field(setupTime; Rec."Setup Time") { }
                field(setupTimeUnitOfMeasCode; Rec."Setup Time Unit of Meas. Code") { }
                field(runTime; Rec."Run Time") { }
                field(runTimeUnitOfMeasCode; Rec."Run Time Unit of Meas. Code") { }
                field(lotSize; Rec."Lot Size") { }
                field(expectedCapacityNeed; Rec."Expected Capacity Need") { }
                field(moveTime; Rec."Move Time") { }
                field(moveTimeUnitOfMeasCode; Rec."Move Time Unit of Meas. Code") { }
                field(waitTime; Rec."Wait Time") { }
                field(waitTimeUnitOfMeasCode; Rec."Wait Time Unit of Meas. Code") { }
                field(scrapFactorPct; Rec."Scrap Factor %") { }
                field(scrapFactorPctAccumulated; Rec."Scrap Factor % (Accumulated)") { }
                field(fixedScrapQtyAccum; Rec."Fixed Scrap Qty. (Accum.)") { }
                field(sendAheadQuantity; Rec."Send-Ahead Quantity") { }
                field(concurrentCapacities; Rec."Concurrent Capacities") { }
                field(startingDateTime; Rec."Starting Date-Time") { }
                field(endingDateTime; Rec."Ending Date-Time") { }
                field(systemModifiedAt; Rec.SystemModifiedAt) { }
            }
        }
    }
}
