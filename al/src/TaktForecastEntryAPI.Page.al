page 70016 "Takt Forecast Entry API"
{
    PageType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktForecastEntry';
    EntitySetName = 'taktForecastEntries';
    SourceTable = "Production Forecast Entry";
    DelayedInsert = true;
    ODataKeyFields = SystemId;
    InsertAllowed = false;
    ModifyAllowed = false;
    DeleteAllowed = false;
    Editable = false;
    Extensible = false;

    layout
    {
        area(Content)
        {
            repeater(records)
            {
                field(systemId; Rec.SystemId) { }
                field(forecastName; Rec."Production Forecast Name") { }
                field(itemNo; Rec."Item No.") { }
                field(forecastDate; Rec."Forecast Date") { }
                field(forecastQuantityBase; Rec."Forecast Quantity (Base)") { }
                field(componentForecast; Rec."Component Forecast") { }
                field(locationCode; Rec."Location Code") { }
            }
        }
    }
}
