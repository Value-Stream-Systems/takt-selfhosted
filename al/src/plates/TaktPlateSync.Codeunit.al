codeunit 70002 "Takt Plate Sync"
{
    // Takt Warehouse sends each license plate that has changed, whole: the plate and everything
    // on it. A plate is written as it is given and its lines are replaced, so sending the same
    // plate twice changes nothing. Nothing here touches inventory.

    procedure SyncPlates(Location: Record Location; PlatesJson: Text): Integer
    var
        Plate: Record "Takt License Plate";
        Line: Record "Takt License Plate Line";
        Plates: JsonArray;
        Lines: JsonArray;
        PlateToken: JsonToken;
        LineToken: JsonToken;
        LinesToken: JsonToken;
        PlateObj: JsonObject;
        LineObj: JsonObject;
        No: Code[20];
        LineNo: Integer;
        Done: Integer;
    begin
        if not Plates.ReadFrom(PlatesJson) then
            Error(BadPlatesErr);
        foreach PlateToken in Plates do begin
            PlateObj := PlateToken.AsObject();
            No := CopyStr(TextOf(PlateObj, 'no'), 1, MaxStrLen(No));
            if No = '' then
                Error(BadPlatesErr);
            if not Plate.Get(No) then begin
                Plate.Init();
                Plate."No." := No;
                Plate.Insert();
            end;
            Plate."Location Code" := Location.Code;
            Plate."Bin Code" := CopyStr(TextOf(PlateObj, 'bin'), 1, MaxStrLen(Plate."Bin Code"));
            Plate.Kind := KindOf(TextOf(PlateObj, 'kind'));
            Plate.Status := StatusOf(TextOf(PlateObj, 'status'));
            Plate."Parent No." := CopyStr(TextOf(PlateObj, 'parent'), 1, MaxStrLen(Plate."Parent No."));
            Plate."Source Type" := CopyStr(TextOf(PlateObj, 'sourceType'), 1, MaxStrLen(Plate."Source Type"));
            Plate."Source No." := CopyStr(TextOf(PlateObj, 'sourceNo'), 1, MaxStrLen(Plate."Source No."));
            Plate."Created By" := CopyStr(TextOf(PlateObj, 'createdBy'), 1, MaxStrLen(Plate."Created By"));
            Plate."Created At" := DateTimeOf(TextOf(PlateObj, 'createdAt'));
            Plate."Updated At" := DateTimeOf(TextOf(PlateObj, 'updatedAt'));
            Plate.Modify();

            Line.Reset();
            Line.SetRange("Plate No.", No);
            Line.DeleteAll();
            LineNo := 0;
            if PlateObj.Get('lines', LinesToken) then
                if LinesToken.IsArray() then begin
                    Lines := LinesToken.AsArray();
                    foreach LineToken in Lines do begin
                        LineObj := LineToken.AsObject();
                        LineNo += 10000;
                        Line.Init();
                        Line."Plate No." := No;
                        Line."Line No." := LineNo;
                        Line."Item No." := CopyStr(TextOf(LineObj, 'item'), 1, MaxStrLen(Line."Item No."));
                        Line."Lot No." := CopyStr(TextOf(LineObj, 'lot'), 1, MaxStrLen(Line."Lot No."));
                        Line."Serial No." := CopyStr(TextOf(LineObj, 'serial'), 1, MaxStrLen(Line."Serial No."));
                        Line."Expiration Date" := DateOf(TextOf(LineObj, 'expiry'));
                        Line."Quantity (Base)" := DecimalOf(LineObj, 'qtyBase');
                        Line.Insert();
                    end;
                end;
            Done += 1;
        end;
        exit(Done);
    end;

    local procedure KindOf(Value: Text): Enum "Takt Plate Kind"
    begin
        case LowerCase(Value) of
            'carton':
                exit(Enum::"Takt Plate Kind"::Carton);
            'tote':
                exit(Enum::"Takt Plate Kind"::Tote);
        end;
        exit(Enum::"Takt Plate Kind"::Pallet);
    end;

    local procedure StatusOf(Value: Text): Enum "Takt Plate Status"
    begin
        case LowerCase(Value) of
            'new':
                exit(Enum::"Takt Plate Status"::New);
            'open':
                exit(Enum::"Takt Plate Status"::Open);
            'stored':
                exit(Enum::"Takt Plate Status"::Stored);
            'staged':
                exit(Enum::"Takt Plate Status"::Staged);
            'shipped':
                exit(Enum::"Takt Plate Status"::Shipped);
            'closed':
                exit(Enum::"Takt Plate Status"::Closed);
            'missing':
                exit(Enum::"Takt Plate Status"::Missing);
        end;
        Error(BadStatusErr, Value);
    end;

    local procedure TextOf(Obj: JsonObject; Name: Text): Text
    var
        Token: JsonToken;
    begin
        if Obj.Get(Name, Token) then
            if Token.IsValue() then
                if not Token.AsValue().IsNull() then
                    exit(Token.AsValue().AsText());
        exit('');
    end;

    local procedure DecimalOf(Obj: JsonObject; Name: Text): Decimal
    var
        Token: JsonToken;
    begin
        if Obj.Get(Name, Token) then
            if Token.IsValue() then
                if not Token.AsValue().IsNull() then
                    exit(Token.AsValue().AsDecimal());
        exit(0);
    end;

    local procedure DateOf(Value: Text) Result: Date
    begin
        if Value = '' then
            exit(0D);
        if not Evaluate(Result, CopyStr(Value, 1, 10), 9) then
            exit(0D);
    end;

    local procedure DateTimeOf(Value: Text) Result: DateTime
    begin
        if Value = '' then
            exit(0DT);
        if not Evaluate(Result, Value, 9) then
            exit(0DT);
    end;

    var
        BadPlatesErr: Label 'The license plates could not be read.';
        BadStatusErr: Label '%1 is not a license plate status.', Comment = '%1 = the status that was sent';
}
