page 70029 "Takt Whse Activity API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseActivity';
    EntitySetName = 'taktWhseActivities';
    SourceTable = "Warehouse Activity Header";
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
                field(type; Rec.Type) { Editable = false; }
                field(no; Rec."No.") { Editable = false; }
                field(locationCode; Rec."Location Code") { Editable = false; }
                field(assignedUserId; Rec."Assigned User ID") { Editable = false; }
                field(noOfLines; Rec."No. of Lines") { Editable = false; }
                field(sourceDocument; Rec."Source Document") { Editable = false; }
                field(sourceNo; Rec."Source No.") { Editable = false; }
                field(systemModifiedAt; Rec.SystemModifiedAt) { Editable = false; }
            }
        }
    }

    [ServiceEnabled]
    procedure register(var actionContext: WebServiceActionContext)
    var
        TaktWhseWriteback: Codeunit "Takt Whse. Writeback";
    begin
        TaktWhseWriteback.RegisterActivity(Rec);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Whse Activity API");
        actionContext.SetResultCode(WebServiceActionResultCode::Deleted);
    end;

    /// <summary>
    /// Register what was really done on the floor when it is not what the lines say: a different
    /// lot or serial number, part of the quantity from another bin or in another unit, or one
    /// line done in several parts. parts is JSON:
    /// [{"take": 10000, "place": 20000, "parts": [{"qtyBase": 12, "bin": "", "toBin": "",
    /// "lot": "", "serial": "", "uom": ""}]}]. Blank means "as the line says".
    /// Lines are split to match, then the activity is registered, all in one transaction.
    /// </summary>
    [ServiceEnabled]
    procedure registerParts(var actionContext: WebServiceActionContext; parts: Text)
    var
        TaktWhseWriteback: Codeunit "Takt Whse. Writeback";
    begin
        TaktWhseWriteback.RegisterParts(Rec, parts);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Whse Activity API");
        actionContext.SetResultCode(WebServiceActionResultCode::Deleted);
    end;

    /// <summary>
    /// Sandbox only: delete an open pick, put-away or movement. What it had reserved is free again.
    /// </summary>
    [ServiceEnabled]
    procedure deleteActivity(var actionContext: WebServiceActionContext)
    var
        TaktWhseWriteback: Codeunit "Takt Whse. Writeback";
    begin
        TaktWhseWriteback.DeleteActivity(Rec);
        actionContext.SetObjectType(ObjectType::Page);
        actionContext.SetObjectId(Page::"Takt Whse Activity API");
        actionContext.SetResultCode(WebServiceActionResultCode::Deleted);
    end;
}
