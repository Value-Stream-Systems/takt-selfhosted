page 70014 "Takt Routing Line API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktRoutingLine';
    EntitySetName = 'taktRoutingLines';
    SourceTable = "Routing Line";
    DelayedInsert = true;
    ODataKeyFields = SystemId;
    InsertAllowed = false;
    DeleteAllowed = false;
    ModifyAllowed = false;
    Extensible = false;

    layout
    {
        area(Content)
        {
            repeater(records)
            {
                field(systemId; Rec.SystemId) { Editable = false; }
                field(routingNo; Rec."Routing No.") { Editable = false; }
                field(versionCode; Rec."Version Code") { Editable = false; }
                field(operationNo; Rec."Operation No.") { Editable = false; }
                field(type; Rec.Type) { Editable = false; }
                field(no; Rec."No.") { Editable = false; }
                field(description; Rec.Description) { Editable = false; }
                field(setupTime; Rec."Setup Time") { Editable = false; }
                field(setupTimeUnitOfMeasCode; Rec."Setup Time Unit of Meas. Code") { Editable = false; }
                field(runTime; Rec."Run Time") { Editable = false; }
                field(runTimeUnitOfMeasCode; Rec."Run Time Unit of Meas. Code") { Editable = false; }
                field(lotSize; Rec."Lot Size") { Editable = false; }
            }
        }
    }

    [ServiceEnabled]
    procedure updateTimes(var actionContext: WebServiceActionContext; newSetupTime: Decimal; newRunTime: Decimal)
    var
        TaktWriteback: Codeunit "Takt Writeback";
    begin
        TaktWriteback.UpdateRoutingTimes(Rec, newSetupTime, newRunTime);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Routing Line API");
        actionContext.AddEntityKey(Rec.FieldNo(SystemId), Rec.SystemId);
        actionContext.SetResultCode(WebServiceActionResultCode::Updated);
    end;
}
