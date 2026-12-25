codeunit 70001 "Takt Whse. Writeback"
{
    /// <summary>
    /// Create warehouse picks for a warehouse shipment — the same report the
    /// Create Pick action on the Warehouse Shipment page runs, so bin
    /// selection, breakbulk, FEFO and reservations follow standard rules.
    /// </summary>
    procedure CreatePick(var WhseShptHeader: Record "Warehouse Shipment Header")
    var
        WhseShptLine: Record "Warehouse Shipment Line";
        WhseShipmentRelease: Codeunit "Whse.-Shipment Release";
        WhseShipmentCreatePick: Report "Whse.-Shipment - Create Pick";
    begin
        if WhseShptHeader.Status = WhseShptHeader.Status::Open then
            WhseShipmentRelease.Release(WhseShptHeader);
        WhseShptLine.SetRange("No.", WhseShptHeader."No.");
        WhseShptLine.SetFilter(Quantity, '>0');
        WhseShptLine.SetRange("Completely Picked", false);
        if not WhseShptLine.FindFirst() then
            Error(NothingToPickErr, WhseShptHeader."No.");
        WhseShipmentCreatePick.SetWhseShipmentLine(WhseShptLine, WhseShptHeader);
        // Nobody is assigned: Takt hands the lines out on the floor. Left alone, the report copies
        // the shipment's Assigned User ID, which for a shipment Takt created is the service
        // account, and that is not a warehouse employee.
        WhseShipmentCreatePick.Initialize('', "Whse. Activity Sorting Method"::None, false, false, false);
        WhseShipmentCreatePick.SetHideValidationDialog(true);
        WhseShipmentCreatePick.UseRequestPage(false);
        WhseShipmentCreatePick.RunModal();
    end;

    /// <summary>
    /// One warehouse shipment for several released sales orders — what Get Source Documents does
    /// from the Warehouse Shipment page, without the selection dialog. The report creates the
    /// shipment for the first order and adds the others to it.
    /// </summary>
    procedure CreateShipment(Location: Record Location; SourceNos: Text; var WhseShptHeader: Record "Warehouse Shipment Header")
    var
        SalesHeader: Record "Sales Header";
        WhseRqst: Record "Warehouse Request";
        GetSourceDocuments: Report "Get Source Documents";
        No: Text;
        HeaderCreated: Boolean;
    begin
        foreach No in SourceNos.Split('|') do begin
            No := No.Trim();
            if No <> '' then begin
                SalesHeader.Get(SalesHeader."Document Type"::Order, CopyStr(No, 1, MaxStrLen(SalesHeader."No.")));
                SalesHeader.TestField(Status, SalesHeader.Status::Released);
                WhseRqst.Reset();
                WhseRqst.SetRange(Type, WhseRqst.Type::Outbound);
                WhseRqst.SetRange("Location Code", Location.Code);
                WhseRqst.SetRange("Source Type", Database::"Sales Line");
                WhseRqst.SetRange("Source Subtype", SalesHeader."Document Type"::Order.AsInteger());
                WhseRqst.SetRange("Source No.", SalesHeader."No.");
                WhseRqst.SetRange("Document Status", WhseRqst."Document Status"::Released);
                WhseRqst.SetRange("Completely Handled", false);
                if WhseRqst.IsEmpty() then
                    Error(NothingToShipErr, SalesHeader."No.", Location.Code);

                Clear(GetSourceDocuments);
                if HeaderCreated then
                    GetSourceDocuments.SetOneCreatedShptHeader(WhseShptHeader);
                GetSourceDocuments.SetSkipBlocked(true);
                GetSourceDocuments.SetHideDialog(true);
                GetSourceDocuments.UseRequestPage(false);
                GetSourceDocuments.SetTableView(WhseRqst);
                GetSourceDocuments.RunModal();
                if not HeaderCreated then begin
                    GetSourceDocuments.GetLastShptHeader(WhseShptHeader);
                    HeaderCreated := WhseShptHeader."No." <> '';
                end;
                if not HeaderCreated then
                    Error(NothingToShipErr, SalesHeader."No.", Location.Code);
            end;
        end;
        if not HeaderCreated then
            Error(NoOrdersErr);
        WhseShptHeader.Find();
        if WhseShptHeader."Assigned User ID" <> '' then begin
            // created by a service account, not by the person who will work it
            WhseShptHeader."Assigned User ID" := '';
            WhseShptHeader."Assignment Date" := 0D;
            WhseShptHeader."Assignment Time" := 0T;
            WhseShptHeader.Modify();
        end;
    end;

    /// <summary>
    /// One warehouse receipt for several released purchase orders — what Get Source Documents
    /// does from the Warehouse Receipt page, without the selection dialog.
    /// </summary>
    procedure CreateReceipt(Location: Record Location; SourceNos: Text; var WhseRcptHeader: Record "Warehouse Receipt Header")
    begin
        CreateReceiptFrom(Location, 'purchase', SourceNos, WhseRcptHeader);
    end;

    /// <summary>
    /// The same for the other documents a warehouse receives: SourceDocument is 'purchase',
    /// 'transfer' (an inbound transfer order, for what has been shipped) or 'return' (a sales
    /// return order).
    /// </summary>
    procedure CreateReceiptFrom(Location: Record Location; SourceDocument: Text; SourceNos: Text; var WhseRcptHeader: Record "Warehouse Receipt Header")
    var
        WhseRqst: Record "Warehouse Request";
        GetSourceDocuments: Report "Get Source Documents";
        No: Text;
        DocNo: Code[20];
        SourceType: Integer;
        SourceSubtype: Integer;
        HeaderCreated: Boolean;
    begin
        case LowerCase(SourceDocument.Trim()) of
            '', 'purchase':
                begin
                    SourceType := Database::"Purchase Line";
                    SourceSubtype := Enum::"Purchase Document Type"::Order.AsInteger();
                end;
            'transfer':
                begin
                    SourceType := Database::"Transfer Line";
                    SourceSubtype := Enum::"Transfer Direction"::Inbound.AsInteger();
                end;
            'return':
                begin
                    SourceType := Database::"Sales Line";
                    SourceSubtype := Enum::"Sales Document Type"::"Return Order".AsInteger();
                end;
            else
                Error(BadSourceErr, SourceDocument);
        end;
        foreach No in SourceNos.Split('|') do begin
            No := No.Trim();
            if No <> '' then begin
                DocNo := CopyStr(No, 1, MaxStrLen(DocNo));
                TestSourceReleased(SourceType, DocNo);
                WhseRqst.Reset();
                WhseRqst.SetRange(Type, WhseRqst.Type::Inbound);
                WhseRqst.SetRange("Location Code", Location.Code);
                WhseRqst.SetRange("Source Type", SourceType);
                WhseRqst.SetRange("Source Subtype", SourceSubtype);
                WhseRqst.SetRange("Source No.", DocNo);
                WhseRqst.SetRange("Document Status", WhseRqst."Document Status"::Released);
                WhseRqst.SetRange("Completely Handled", false);
                if WhseRqst.IsEmpty() then
                    Error(NothingToReceiveErr, DocNo, Location.Code);

                Clear(GetSourceDocuments);
                if HeaderCreated then
                    GetSourceDocuments.SetOneCreatedReceiptHeader(WhseRcptHeader);
                GetSourceDocuments.SetSkipBlocked(true);
                GetSourceDocuments.SetHideDialog(true);
                GetSourceDocuments.UseRequestPage(false);
                GetSourceDocuments.SetTableView(WhseRqst);
                GetSourceDocuments.RunModal();
                if not HeaderCreated then begin
                    GetSourceDocuments.GetLastReceiptHeader(WhseRcptHeader);
                    HeaderCreated := WhseRcptHeader."No." <> '';
                end;
                if not HeaderCreated then
                    Error(NothingToReceiveErr, DocNo, Location.Code);
            end;
        end;
        if not HeaderCreated then
            Error(NoOrdersErr);
        WhseRcptHeader.Find();
        if WhseRcptHeader."Assigned User ID" <> '' then begin
            WhseRcptHeader."Assigned User ID" := '';
            WhseRcptHeader."Assignment Date" := 0D;
            WhseRcptHeader."Assignment Time" := 0T;
            WhseRcptHeader.Modify();
        end;
    end;

    local procedure TestSourceReleased(SourceType: Integer; DocNo: Code[20])
    var
        PurchHeader: Record "Purchase Header";
        SalesHeader: Record "Sales Header";
        TransHeader: Record "Transfer Header";
    begin
        case SourceType of
            Database::"Purchase Line":
                begin
                    PurchHeader.Get(PurchHeader."Document Type"::Order, DocNo);
                    PurchHeader.TestField(Status, PurchHeader.Status::Released);
                end;
            Database::"Sales Line":
                begin
                    SalesHeader.Get(SalesHeader."Document Type"::"Return Order", DocNo);
                    SalesHeader.TestField(Status, SalesHeader.Status::Released);
                end;
            Database::"Transfer Line":
                begin
                    TransHeader.Get(DocNo);
                    TransHeader.TestField(Status, TransHeader.Status::Released);
                end;
        end;
    end;

    /// <summary>
    /// Post a warehouse receipt for what was counted on the dock. Only the lines named are
    /// received, for the quantity counted; more than is outstanding is refused. The lot and
    /// serial numbers counted become the item tracking of the source line (see
    /// SetReceiptTracking), and the standard posting creates the put-away. Nothing is committed
    /// unless the whole receipt posts.
    /// </summary>
    procedure PostReceipt(var WhseRcptHeader: Record "Warehouse Receipt Header"; LinesJson: Text)
    var
        WhseRcptLine: Record "Warehouse Receipt Line";
        WhsePostReceipt: Codeunit "Whse.-Post Receipt";
        Lines: JsonArray;
        Tracking: JsonArray;
        LineToken: JsonToken;
        TrackingToken: JsonToken;
        Line: JsonObject;
        QtyBase: Decimal;
    begin
        if not Lines.ReadFrom(LinesJson) then
            Error(BadLinesErr);
        WhseRcptLine.SetRange("No.", WhseRcptHeader."No.");
        WhseRcptLine.SetFilter("Qty. to Receive", '<>0');
        while WhseRcptLine.FindFirst() do begin
            WhseRcptLine.Validate("Qty. to Receive", 0);
            WhseRcptLine.Modify(true);
        end;
        foreach LineToken in Lines do begin
            Line := LineToken.AsObject();
            WhseRcptLine.Get(WhseRcptHeader."No.", JsonInteger(Line, 'line'));
            QtyBase := JsonDecimal(Line, 'qtyBase');
            if QtyBase <= 0 then
                Error(BadQtyErr);
            if QtyBase > WhseRcptLine."Qty. Outstanding (Base)" then
                Error(TooMuchReceivedErr, QtyBase, WhseRcptLine."Qty. Outstanding (Base)", WhseRcptLine."Item No.", WhseRcptLine."Source No.");
            if WhseRcptLine."Qty. per Unit of Measure" > 0 then
                WhseRcptLine.Validate("Qty. to Receive", QtyBase / WhseRcptLine."Qty. per Unit of Measure")
            else
                WhseRcptLine.Validate("Qty. to Receive", QtyBase);
            WhseRcptLine.Modify(true);
            Clear(Tracking);
            if Line.Get('tracking', TrackingToken) then
                if TrackingToken.IsArray() then
                    Tracking := TrackingToken.AsArray();
            SetReceiptTracking(WhseRcptLine, Tracking, QtyBase);
        end;
        WhseRcptLine.Reset();
        WhseRcptLine.SetRange("No.", WhseRcptHeader."No.");
        WhseRcptLine.SetFilter("Qty. to Receive", '>0');
        if not WhseRcptLine.FindFirst() then
            Error(NothingCountedErr, WhseRcptHeader."No.");
        WhseRcptLine.SetRange("Qty. to Receive");
        WhsePostReceipt.SetHideValidationDialog(true);
        WhsePostReceipt.SetSuppressCommit(true);
        WhsePostReceipt.Run(WhseRcptLine);
    end;

    /// <summary>
    /// Make the item tracking of the source line say what the dock counted, the way the Item
    /// Tracking Lines page would be filled in before posting.
    ///
    /// A purchase or sales return line may already carry lot or serial numbers that someone
    /// entered on the order. What the dock scanned is the truth: a number that is already there
    /// is confirmed (its Qty. to Handle is set), a number that is not there is added, and numbers
    /// that were expected but did not arrive give way when the line would otherwise hold more
    /// than is outstanding. What was expected and is still to come stays on the line.
    ///
    /// An inbound transfer is different: its lots were posted when the other location shipped,
    /// so they can only be confirmed. A number that is not in transit is refused.
    ///
    /// With nothing scanned, tracking already on the line is used as it stands when it adds up
    /// to what was counted; otherwise Business Central cannot know which numbers arrived.
    /// </summary>
    local procedure SetReceiptTracking(WhseRcptLine: Record "Warehouse Receipt Line"; Tracking: JsonArray; QtyBase: Decimal)
    var
        OnLine: Record "Reservation Entry";
        TempWanted: Record "Tracking Specification" temporary;
        TempHave: Record "Tracking Specification" temporary;
        Token: JsonToken;
        Entry: JsonObject;
        LotNo: Code[50];
        SerialNo: Code[50];
        ExpiryText: Text;
        Expiry: Date;
        Part: Decimal;
        Wanted: Decimal;
        Have: Decimal;
        Total: Decimal;
        ToAdd: Decimal;
        Over: Decimal;
        Keep: Decimal;
        OutstandingBase: Decimal;
        InTransit: Boolean;
        NextNo: Integer;
    begin
        if not FilterSourceTracking(WhseRcptLine, OnLine, InTransit) then begin
            if Tracking.Count() > 0 then
                Error(TrackingSourceErr, WhseRcptLine."Source No.");
            exit;
        end;

        foreach Token in Tracking do begin
            Entry := Token.AsObject();
            LotNo := JsonCode50(Entry, 'lot');
            SerialNo := JsonCode50(Entry, 'serial');
            Part := JsonDecimal(Entry, 'qtyBase');
            if Part <= 0 then
                Error(BadQtyErr);
            if (LotNo = '') and (SerialNo = '') then
                Error(BadLinesErr);
            Expiry := 0D;
            ExpiryText := JsonText(Entry, 'expiry');
            if ExpiryText <> '' then
                Evaluate(Expiry, ExpiryText, 9);
            TempWanted.Reset();
            TempWanted.SetRange("Lot No.", LotNo);
            TempWanted.SetRange("Serial No.", SerialNo);
            if TempWanted.FindFirst() then begin
                TempWanted."Quantity (Base)" += Part;
                if TempWanted."Expiration Date" = 0D then
                    TempWanted."Expiration Date" := Expiry;
                TempWanted.Modify();
            end else begin
                NextNo += 1;
                TempWanted.Init();
                TempWanted."Entry No." := NextNo;
                TempWanted."Lot No." := LotNo;
                TempWanted."Serial No." := SerialNo;
                TempWanted."Quantity (Base)" := Part;
                TempWanted."Expiration Date" := Expiry;
                TempWanted.Insert();
            end;
            Wanted += Part;
        end;
        TempWanted.Reset();

        if TempWanted.IsEmpty() then begin
            if OnLine.IsEmpty() then
                exit;
            OnLine.CalcSums("Quantity (Base)");
            if OnLine."Quantity (Base)" <> QtyBase then
                Error(SayWhichErr, WhseRcptLine."Item No.", WhseRcptLine."Source No.", OnLine."Quantity (Base)", QtyBase);
            if OnLine.FindSet(true) then
                repeat
                    SetToHandle(OnLine, OnLine."Quantity (Base)", 0D);
                until OnLine.Next() = 0;
            exit;
        end;
        if Wanted <> QtyBase then
            Error(TrackingQtyErr, Wanted, QtyBase, WhseRcptLine."Item No.", WhseRcptLine."Source No.");

        // what is on the line now, number by number, and nothing of it to handle yet
        NextNo := 0;
        if OnLine.FindSet(true) then
            repeat
                SetToHandle(OnLine, 0, 0D);
                TempHave.Reset();
                TempHave.SetRange("Lot No.", OnLine."Lot No.");
                TempHave.SetRange("Serial No.", OnLine."Serial No.");
                if TempHave.FindFirst() then begin
                    TempHave."Quantity (Base)" += OnLine."Quantity (Base)";
                    TempHave.Modify();
                end else begin
                    NextNo += 1;
                    TempHave.Init();
                    TempHave."Entry No." := NextNo;
                    TempHave."Lot No." := OnLine."Lot No.";
                    TempHave."Serial No." := OnLine."Serial No.";
                    TempHave."Quantity (Base)" := OnLine."Quantity (Base)";
                    TempHave.Insert();
                end;
                Total += OnLine."Quantity (Base)";
            until OnLine.Next() = 0;
        TempHave.Reset();

        TempWanted.FindSet();
        repeat
            Have := HaveOf(TempHave, TempWanted."Lot No.", TempWanted."Serial No.");
            if TempWanted."Quantity (Base)" > Have then begin
                if InTransit then
                    Error(NotShippedErr, TrackingText(TempWanted."Lot No.", TempWanted."Serial No."), WhseRcptLine."Item No.",
                        WhseRcptLine."Source No.", TempWanted."Quantity (Base)", Have);
                ToAdd += TempWanted."Quantity (Base)" - Have;
            end;
        until TempWanted.Next() = 0;

        if ToAdd > 0 then begin
            // make room: numbers that were expected and did not arrive give way, the last entered first
            OutstandingBase := SourceOutstandingBase(WhseRcptLine);
            Over := Total + ToAdd - OutstandingBase;
            if TempHave.FindLast() then
                repeat
                    if Over > 0 then begin
                        Keep := HaveOf(TempWanted, TempHave."Lot No.", TempHave."Serial No.");
                        if TempHave."Quantity (Base)" > Keep then begin
                            if TempHave."Quantity (Base)" - Keep > Over then
                                Keep := TempHave."Quantity (Base)" - Over;
                            Over -= TempHave."Quantity (Base)" - Keep;
                            ReduceTracking(OnLine, TempHave."Lot No.", TempHave."Serial No.", Keep);
                        end;
                    end;
                until (TempHave.Next(-1) = 0) or (Over <= 0);
            if Over > 0 then
                Error(TooMuchReceivedErr, QtyBase, OutstandingBase, WhseRcptLine."Item No.", WhseRcptLine."Source No.");

            TempWanted.FindSet();
            repeat
                Have := HaveOf(TempHave, TempWanted."Lot No.", TempWanted."Serial No.");
                if TempWanted."Quantity (Base)" > Have then
                    AddTracking(WhseRcptLine, TempWanted."Lot No.", TempWanted."Serial No.", TempWanted."Expiration Date",
                        TempWanted."Quantity (Base)" - Have);
            until TempWanted.Next() = 0;
        end;

        TempWanted.FindSet();
        repeat
            Part := TempWanted."Quantity (Base)";
            Expiry := 0D;
            if not InTransit then
                Expiry := ExpiryOf(WhseRcptLine, TempWanted."Lot No.", TempWanted."Serial No.", TempWanted."Expiration Date");
            OnLine.SetRange("Lot No.", TempWanted."Lot No.");
            OnLine.SetRange("Serial No.", TempWanted."Serial No.");
            if OnLine.FindSet(true) then
                repeat
                    if OnLine."Quantity (Base)" < Part then
                        Have := OnLine."Quantity (Base)"
                    else
                        Have := Part;
                    SetToHandle(OnLine, Have, Expiry);
                    Part -= Have;
                until OnLine.Next() = 0;
            if Part <> 0 then
                Error(TrackingQtyErr, TempWanted."Quantity (Base)" - Part, TempWanted."Quantity (Base)", WhseRcptLine."Item No.", WhseRcptLine."Source No.");
        until TempWanted.Next() = 0;
    end;

    /// <summary>
    /// The item tracking entries of the document line a receipt line receives. False when the
    /// line comes from a document Takt does not know: its tracking is then left alone.
    /// </summary>
    local procedure FilterSourceTracking(WhseRcptLine: Record "Warehouse Receipt Line"; var OnLine: Record "Reservation Entry"; var InTransit: Boolean): Boolean
    begin
        OnLine.Reset();
        InTransit := false;
        case WhseRcptLine."Source Type" of
            Database::"Purchase Line", Database::"Sales Line":
                begin
                    OnLine.SetSourceFilter(WhseRcptLine."Source Type", WhseRcptLine."Source Subtype", WhseRcptLine."Source No.", WhseRcptLine."Source Line No.", true);
                    OnLine.SetSourceFilter('', 0);
                end;
            Database::"Transfer Line":
                begin
                    // what was shipped hangs on the derived (in transit) lines of the transfer line
                    OnLine.SetSourceFilter(Database::"Transfer Line", Enum::"Transfer Direction"::Inbound.AsInteger(), WhseRcptLine."Source No.", -1, true);
                    OnLine.SetSourceFilter('', WhseRcptLine."Source Line No.");
                    InTransit := true;
                end;
            else
                exit(false);
        end;
        OnLine.SetRange(Positive, true);
        OnLine.SetFilter("Item Tracking", '<>%1', OnLine."Item Tracking"::None);
        exit(true);
    end;

    local procedure HaveOf(var TempSpec: Record "Tracking Specification" temporary; LotNo: Code[50]; SerialNo: Code[50]) Qty: Decimal
    begin
        TempSpec.SetRange("Lot No.", LotNo);
        TempSpec.SetRange("Serial No.", SerialNo);
        if TempSpec.FindFirst() then
            Qty := TempSpec."Quantity (Base)";
        TempSpec.SetRange("Lot No.");
        TempSpec.SetRange("Serial No.");
    end;

    local procedure SetToHandle(var OnLine: Record "Reservation Entry"; QtyBase: Decimal; Expiry: Date)
    begin
        // Qty. to Handle and Qty. to Invoice are plain fields here; the Item Tracking Lines page
        // assigns them the same way. Posting resets them to the full quantity afterwards.
        OnLine."Qty. to Handle (Base)" := QtyBase;
        OnLine."Qty. to Invoice (Base)" := QtyBase;
        if Expiry <> 0D then
            OnLine."Expiration Date" := Expiry;
        OnLine.Modify();
    end;

    /// <summary>
    /// Cut one lot or serial number on the line back to KeepBase, through the reservation engine
    /// so that a reservation against it is released properly.
    /// </summary>
    local procedure ReduceTracking(var OnLine: Record "Reservation Entry"; LotNo: Code[50]; SerialNo: Code[50]; KeepBase: Decimal)
    var
        ToCut: Record "Reservation Entry";
        ReservMgt: Codeunit "Reservation Management";
    begin
        ToCut.CopyFilters(OnLine);
        ToCut.SetRange("Item Tracking");
        ToCut.SetRange(Positive);
        ToCut.SetRange("Lot No.", LotNo);
        ToCut.SetRange("Serial No.", SerialNo);
        if not ToCut.FindFirst() then
            exit;
        ReservMgt.SetItemTrackingHandling(1); // allow deletion of item tracking
        ReservMgt.DeleteReservEntries(KeepBase = 0, KeepBase, ToCut);
    end;

    local procedure AddTracking(WhseRcptLine: Record "Warehouse Receipt Line"; LotNo: Code[50]; SerialNo: Code[50]; Expiry: Date; QtyBase: Decimal)
    var
        PurchLine: Record "Purchase Line";
        SalesLine: Record "Sales Line";
        ForReservEntry: Record "Reservation Entry";
        CreateReservEntry: Codeunit "Create Reserv. Entry";
    begin
        ForReservEntry."Lot No." := LotNo;
        ForReservEntry."Serial No." := SerialNo;
        CreateReservEntry.SetDates(0D, ExpiryOf(WhseRcptLine, LotNo, SerialNo, Expiry));
        case WhseRcptLine."Source Type" of
            Database::"Purchase Line":
                begin
                    PurchLine.Get(PurchLine."Document Type"::Order, WhseRcptLine."Source No.", WhseRcptLine."Source Line No.");
                    CreateReservEntry.CreateReservEntryFor(
                        Database::"Purchase Line", PurchLine."Document Type".AsInteger(), PurchLine."Document No.", '', 0,
                        PurchLine."Line No.", PurchLine."Qty. per Unit of Measure",
                        QtyBase / PurchLine."Qty. per Unit of Measure", QtyBase, ForReservEntry);
                    CreateReservEntry.CreateEntry(
                        PurchLine."No.", PurchLine."Variant Code", PurchLine."Location Code", PurchLine.Description,
                        PurchLine."Expected Receipt Date", 0D, 0, Enum::"Reservation Status"::Surplus);
                end;
            Database::"Sales Line":
                begin
                    SalesLine.Get(SalesLine."Document Type"::"Return Order", WhseRcptLine."Source No.", WhseRcptLine."Source Line No.");
                    CreateReservEntry.CreateReservEntryFor(
                        Database::"Sales Line", SalesLine."Document Type".AsInteger(), SalesLine."Document No.", '', 0,
                        SalesLine."Line No.", SalesLine."Qty. per Unit of Measure",
                        QtyBase / SalesLine."Qty. per Unit of Measure", QtyBase, ForReservEntry);
                    CreateReservEntry.CreateEntry(
                        SalesLine."No.", SalesLine."Variant Code", SalesLine."Location Code", SalesLine.Description,
                        SalesLine."Shipment Date", 0D, 0, Enum::"Reservation Status"::Surplus);
                end;
            else
                Error(TrackingSourceErr, WhseRcptLine."Source No.");
        end;
    end;

    local procedure SourceOutstandingBase(WhseRcptLine: Record "Warehouse Receipt Line"): Decimal
    var
        PurchLine: Record "Purchase Line";
        SalesLine: Record "Sales Line";
    begin
        case WhseRcptLine."Source Type" of
            Database::"Purchase Line":
                begin
                    PurchLine.Get(PurchLine."Document Type"::Order, WhseRcptLine."Source No.", WhseRcptLine."Source Line No.");
                    exit(PurchLine."Outstanding Qty. (Base)");
                end;
            Database::"Sales Line":
                begin
                    SalesLine.Get(SalesLine."Document Type"::"Return Order", WhseRcptLine."Source No.", WhseRcptLine."Source Line No.");
                    exit(SalesLine."Outstanding Qty. (Base)");
                end;
        end;
        exit(WhseRcptLine."Qty. Outstanding (Base)");
    end;

    /// <summary>
    /// A lot or serial number that is already in the item ledger has its expiration date; one
    /// that is new takes the date read on the dock.
    /// </summary>
    local procedure ExpiryOf(WhseRcptLine: Record "Warehouse Receipt Line"; LotNo: Code[50]; SerialNo: Code[50]; Scanned: Date): Date
    var
        ItemTrackingSetup: Record "Item Tracking Setup";
        ItemTrackingMgt: Codeunit "Item Tracking Management";
        Known: Date;
        Exists: Boolean;
    begin
        ItemTrackingSetup."Lot No." := LotNo;
        ItemTrackingSetup."Serial No." := SerialNo;
        Known := ItemTrackingMgt.ExistingExpirationDate(WhseRcptLine."Item No.", WhseRcptLine."Variant Code", ItemTrackingSetup, false, Exists);
        if Exists and (Known <> 0D) then
            exit(Known);
        exit(Scanned);
    end;

    local procedure TrackingText(LotNo: Code[50]; SerialNo: Code[50]): Text
    begin
        if SerialNo <> '' then
            exit(StrSubstNo(SerialTxt, SerialNo));
        exit(StrSubstNo(LotTxt, LotNo));
    end;

    /// <summary>
    /// Sandbox only. Delete a warehouse shipment so its orders can be released again. Refused
    /// when anything on it is picked or shipped: that stock is in the ship bin, and deleting the
    /// shipment would strand it there.
    /// </summary>
    procedure DeleteShipment(var WhseShptHeader: Record "Warehouse Shipment Header")
    var
        WhseShptLine: Record "Warehouse Shipment Line";
        WhseActivLine: Record "Warehouse Activity Line";
        WhseShipmentRelease: Codeunit "Whse.-Shipment Release";
    begin
        TestSandbox();
        WhseActivLine.SetRange("Whse. Document Type", WhseActivLine."Whse. Document Type"::Shipment);
        WhseActivLine.SetRange("Whse. Document No.", WhseShptHeader."No.");
        if not WhseActivLine.IsEmpty() then
            Error(HasPicksErr, WhseShptHeader."No.");
        WhseShptLine.SetRange("No.", WhseShptHeader."No.");
        WhseShptLine.SetFilter("Qty. Picked", '<>0');
        if not WhseShptLine.IsEmpty() then
            Error(PickedErr, WhseShptHeader."No.");
        WhseShptLine.SetRange("Qty. Picked");
        WhseShptLine.SetFilter("Qty. Shipped", '<>0');
        if not WhseShptLine.IsEmpty() then
            Error(PickedErr, WhseShptHeader."No.");
        if WhseShptHeader.Status = WhseShptHeader.Status::Released then
            WhseShipmentRelease.Reopen(WhseShptHeader);
        WhseShptHeader.Delete(true);
    end;

    /// <summary>
    /// Sandbox only. Delete an open warehouse activity, as Delete does on the pick page.
    /// </summary>
    procedure DeleteActivity(var WhseActivHeader: Record "Warehouse Activity Header")
    begin
        TestSandbox();
        WhseActivHeader.Delete(true);
    end;

    local procedure TestSandbox()
    var
        EnvironmentInformation: Codeunit "Environment Information";
    begin
        if not EnvironmentInformation.IsSandbox() then
            Error(SandboxOnlyErr);
    end;

    /// <summary>
    /// Register a warehouse pick, put-away or movement for the quantities in
    /// Qty. to Handle — the same codeunit the Register action runs. Takt sets
    /// Qty. to Handle on each line from what was confirmed on the handheld;
    /// breakbulk lines are set here to match.
    /// </summary>
    procedure RegisterActivity(var WhseActivHeader: Record "Warehouse Activity Header")
    var
        WhseActivLine: Record "Warehouse Activity Line";
        WhseActivityRegister: Codeunit "Whse.-Activity-Register";
    begin
        SetBreakbulkQtyToHandle(WhseActivHeader);
        WhseActivLine.SetRange("Activity Type", WhseActivHeader.Type);
        WhseActivLine.SetRange("No.", WhseActivHeader."No.");
        WhseActivLine.SetFilter("Qty. to Handle", '>0');
        if WhseActivLine.IsEmpty() then
            Error(NothingToRegisterErr, WhseActivHeader."No.");
        WhseActivLine.SetRange("Qty. to Handle");
        WhseActivLine.FindFirst();
        WhseActivityRegister.ShowHideDialog(true);
        WhseActivityRegister.Run(WhseActivLine);
    end;

    /// <summary>
    /// Register an activity for what was really done when that differs from its lines: another
    /// lot or serial number, part of the quantity from another bin or in another unit, or one
    /// line done in several parts. Each handled line is split to match its parts with the same
    /// functions the Split Line and Change Unit of Measure actions use, then the activity is
    /// registered. Any error rolls the whole call back, so the lines are never left half changed.
    /// </summary>
    procedure RegisterParts(var WhseActivHeader: Record "Warehouse Activity Header"; PartsJson: Text)
    var
        WhseActivLine: Record "Warehouse Activity Line";
        Handles: JsonArray;
        HandleToken: JsonToken;
        PartsToken: JsonToken;
        Handle: JsonObject;
    begin
        if not Handles.ReadFrom(PartsJson) then
            Error(BadPartsErr);
        // only what a part names is handled
        WhseActivLine.SetRange("Activity Type", WhseActivHeader.Type);
        WhseActivLine.SetRange("No.", WhseActivHeader."No.");
        WhseActivLine.SetRange("Breakbulk No.", 0);
        WhseActivLine.SetFilter("Qty. to Handle", '<>0');
        while WhseActivLine.FindFirst() do begin
            WhseActivLine.Validate("Qty. to Handle", 0);
            WhseActivLine.Modify(true);
        end;
        foreach HandleToken in Handles do begin
            Handle := HandleToken.AsObject();
            if not Handle.Get('parts', PartsToken) then
                Error(BadPartsErr);
            ApplyParts(WhseActivHeader, JsonInteger(Handle, 'take'), JsonInteger(Handle, 'place'), PartsToken.AsArray());
        end;
        TrimBreakbulk(WhseActivHeader);
        RegisterActivity(WhseActivHeader);
    end;

    /// <summary>
    /// A pick line taken from another bin, or as whole cases, no longer needs the cases that
    /// were to be opened for it. Left on the pick, those breakbulk lines keep their claim on
    /// the stock and keep the pick open with nothing to do. They are cut back to what the pick
    /// lines still in that bin need, last one first, whole cases only.
    /// </summary>
    local procedure TrimBreakbulk(WhseActivHeader: Record "Warehouse Activity Header")
    var
        PlaceLine: Record "Warehouse Activity Line";
        TakeLine: Record "Warehouse Activity Line";
        PickLine: Record "Warehouse Activity Line";
        Siblings: Record "Warehouse Activity Line";
        PlaceLineNos: List of [Integer];
        PlaceLineNo: Integer;
        ExcessBase: Decimal;
        CasesOff: Decimal;
    begin
        PlaceLine.SetRange("Activity Type", WhseActivHeader.Type);
        PlaceLine.SetRange("No.", WhseActivHeader."No.");
        PlaceLine.SetFilter("Breakbulk No.", '<>0');
        PlaceLine.SetRange("Action Type", PlaceLine."Action Type"::Place);
        if not PlaceLine.Find('+') then
            exit;
        repeat
            PlaceLineNos.Add(PlaceLine."Line No.");
        until PlaceLine.Next(-1) = 0;

        foreach PlaceLineNo in PlaceLineNos do begin
            PlaceLine.Get(WhseActivHeader.Type, WhseActivHeader."No.", PlaceLineNo);
            PickLine.Reset();
            FilterSameStock(PickLine, PlaceLine);
            PickLine.SetRange("Breakbulk No.", 0);
            PickLine.SetRange("Action Type", PickLine."Action Type"::Take);
            PickLine.CalcSums("Qty. Outstanding (Base)");
            Siblings.Reset();
            FilterSameStock(Siblings, PlaceLine);
            Siblings.SetFilter("Breakbulk No.", '<>0');
            Siblings.SetRange("Action Type", Siblings."Action Type"::Place);
            Siblings.CalcSums("Qty. Outstanding (Base)");
            ExcessBase := Siblings."Qty. Outstanding (Base)" - PickLine."Qty. Outstanding (Base)";

            TakeLine.Reset();
            TakeLine.SetRange("Activity Type", PlaceLine."Activity Type");
            TakeLine.SetRange("No.", PlaceLine."No.");
            TakeLine.SetRange("Breakbulk No.", PlaceLine."Breakbulk No.");
            TakeLine.SetRange("Action Type", TakeLine."Action Type"::Take);
            TakeLine.SetRange("Item No.", PlaceLine."Item No.");
            TakeLine.SetRange("Variant Code", PlaceLine."Variant Code");
            if (ExcessBase > 0) and TakeLine.FindFirst() and (TakeLine."Qty. per Unit of Measure" > 0) then begin
                CasesOff := Round(ExcessBase / TakeLine."Qty. per Unit of Measure", 1, '<');
                if CasesOff >= TakeLine."Qty. Outstanding" then begin
                    if (TakeLine."Qty. Handled" = 0) and (PlaceLine."Qty. Handled" = 0) then begin
                        DropLine(TakeLine);
                        DropLine(PlaceLine);
                    end;
                end else
                    if CasesOff > 0 then begin
                        ReduceLine(TakeLine, CasesOff * TakeLine."Qty. per Unit of Measure");
                        ReduceLine(PlaceLine, CasesOff * TakeLine."Qty. per Unit of Measure");
                    end;
            end;
        end;
    end;

    local procedure DropLine(Line: Record "Warehouse Activity Line")
    begin
        // as registering removes a finished line: without the delete trigger, which would take
        // every line of the shipment line with it
        Line.Delete();
        Line.DeleteBinContent(Line."Action Type"::Place.AsInteger());
    end;

    local procedure ReduceLine(var Line: Record "Warehouse Activity Line"; ByBase: Decimal)
    var
        By: Decimal;
    begin
        if Line."Qty. per Unit of Measure" > 0 then
            By := ByBase / Line."Qty. per Unit of Measure"
        else
            By := ByBase;
        Line.Quantity -= By;
        Line."Qty. (Base)" -= ByBase;
        Line."Qty. Outstanding" -= By;
        Line."Qty. Outstanding (Base)" -= ByBase;
        Line.Validate("Qty. to Handle", Line."Qty. Outstanding");
        Line.Modify(true);
    end;

    local procedure ApplyParts(WhseActivHeader: Record "Warehouse Activity Header"; TakeLineNo: Integer; PlaceLineNo: Integer; Parts: JsonArray)
    var
        TakeLine: Record "Warehouse Activity Line";
        PlaceLine: Record "Warehouse Activity Line";
        Rest: Record "Warehouse Activity Line";
        PartToken: JsonToken;
        Part: JsonObject;
        FromBin: Code[20];
        ToBin: Code[20];
        QtyBase: Decimal;
        TakenBase: Decimal;
        PartNo: Integer;
        IsPutAway: Boolean;
        IsLast: Boolean;
    begin
        TakeLine.Get(WhseActivHeader.Type, WhseActivHeader."No.", TakeLineNo);
        TakeLine.TestField("Action Type", TakeLine."Action Type"::Take);
        FromBin := TakeLine."Bin Code";
        if PlaceLineNo <> 0 then begin
            PlaceLine.Get(WhseActivHeader.Type, WhseActivHeader."No.", PlaceLineNo);
            PlaceLine.TestField("Action Type", PlaceLine."Action Type"::Place);
            ToBin := PlaceLine."Bin Code";
        end;
        // Business Central never splits the take of a put-away: what came off the dock is one
        // line, and only where it goes can differ
        IsPutAway := WhseActivHeader.Type = WhseActivHeader.Type::"Put-away";
        foreach PartToken in Parts do begin
            PartNo += 1;
            IsLast := PartNo = Parts.Count();
            Part := PartToken.AsObject();
            QtyBase := JsonDecimal(Part, 'qtyBase');
            if QtyBase <= 0 then
                Error(BadQtyErr);
            if IsPutAway then
                TakenBase += QtyBase
            else begin
                TakeLine.Find(); // as it is now: changing one line can touch its neighbours
                Carve(TakeLine, Rest, QtyBase, IsLast);
                SetBin(TakeLine, JsonCode(Part, 'bin'), FromBin);
                SetTracking(TakeLine, JsonCode50(Part, 'lot'), JsonCode50(Part, 'serial'));
                SetUnit(TakeLine, JsonCode(Part, 'uom'));
                SetQtyToHandleBase(TakeLine, QtyBase);
                if not IsLast then
                    TakeLine := Rest;
            end;
            if PlaceLineNo <> 0 then begin
                PlaceLine.Find();
                Carve(PlaceLine, Rest, QtyBase, IsLast);
                SetBin(PlaceLine, JsonCode(Part, 'toBin'), ToBin);
                SetTracking(PlaceLine, JsonCode50(Part, 'lot'), JsonCode50(Part, 'serial'));
                SetQtyToHandleBase(PlaceLine, QtyBase);
                if not IsLast then
                    PlaceLine := Rest;
            end;
        end;
        if IsPutAway then begin
            // a take that Business Central put away to several bins is named by a handle for
            // each of its place lines: what they take adds up on the one take line
            TakeLine.Find();
            SetQtyToHandleBase(TakeLine, TakeLine."Qty. to Handle (Base)" + TakenBase);
        end;
    end;

    /// <summary>
    /// Cut this part off the line: afterwards Line is exactly the part and Rest holds what is
    /// left. The last part is not cut, so a short quantity stays outstanding on its line.
    /// </summary>
    local procedure Carve(var Line: Record "Warehouse Activity Line"; var Rest: Record "Warehouse Activity Line"; QtyBase: Decimal; IsLast: Boolean)
    begin
        if QtyBase > Line."Qty. Outstanding (Base)" then
            Error(TooMuchErr, QtyBase, Line."Qty. Outstanding (Base)", Line."No.", Line."Line No.");
        if IsLast then
            exit;
        if QtyBase = Line."Qty. Outstanding (Base)" then
            Error(TooMuchErr, QtyBase, 0, Line."No.", Line."Line No.");
        SetQtyToHandleBase(Line, QtyBase);
        Line.SplitLine(Line, Rest);
    end;

    local procedure SetQtyToHandleBase(var Line: Record "Warehouse Activity Line"; QtyBase: Decimal)
    begin
        if Line."Qty. per Unit of Measure" > 0 then
            Line.Validate("Qty. to Handle", QtyBase / Line."Qty. per Unit of Measure")
        else
            Line.Validate("Qty. to Handle", QtyBase);
        Line.Modify(true);
    end;

    local procedure SetBin(var Line: Record "Warehouse Activity Line"; BinCode: Code[20]; Otherwise: Code[20])
    var
        Bin: Record Bin;
    begin
        // a split leaves the new line without a bin, so the bin is always stated
        if BinCode = '' then
            BinCode := Otherwise;
        if (BinCode = '') or (BinCode = Line."Bin Code") then
            exit;
        Bin.Get(Line."Location Code", BinCode);
        Line."Zone Code" := Bin."Zone Code";
        Line.Validate("Bin Code", Bin.Code);
        Line.Modify(true);
    end;

    local procedure SetTracking(var Line: Record "Warehouse Activity Line"; LotNo: Code[50]; SerialNo: Code[50])
    var
        Was: Record "Warehouse Activity Line";
    begin
        Was := Line;
        if (LotNo <> '') and (LotNo <> Line."Lot No.") then begin
            Line.Validate("Lot No.", LotNo);
            Line.UpdateExpirationDate(Line.FieldNo("Lot No."));
        end;
        if (SerialNo <> '') and (SerialNo <> Line."Serial No.") then begin
            Line.Validate("Serial No.", SerialNo);
            Line.UpdateExpirationDate(Line.FieldNo("Serial No."));
        end;
        if (Line."Lot No." = Was."Lot No.") and (Line."Serial No." = Was."Serial No.") then
            exit;
        Line.Modify(true);
        if Line."Action Type" = Line."Action Type"::Take then
            SetBreakbulkTracking(Was, Line);
    end;

    /// <summary>
    /// A case opened for this pick line is the same lot as the pieces taken from it.
    /// </summary>
    local procedure SetBreakbulkTracking(Was: Record "Warehouse Activity Line"; Now: Record "Warehouse Activity Line")
    var
        Bulk: Record "Warehouse Activity Line";
        BulkLine: Record "Warehouse Activity Line";
    begin
        if Was."Bin Code" <> Now."Bin Code" then
            exit;
        Bulk.SetRange("Activity Type", Was."Activity Type");
        Bulk.SetRange("No.", Was."No.");
        Bulk.SetFilter("Breakbulk No.", '<>0');
        Bulk.SetRange("Whse. Document Type", Was."Whse. Document Type");
        Bulk.SetRange("Whse. Document No.", Was."Whse. Document No.");
        Bulk.SetRange("Whse. Document Line No.", Was."Whse. Document Line No.");
        Bulk.SetRange("Bin Code", Was."Bin Code");
        Bulk.SetRange("Item No.", Was."Item No.");
        Bulk.SetRange("Variant Code", Was."Variant Code");
        Bulk.SetRange("Lot No.", Was."Lot No.");
        Bulk.SetRange("Serial No.", Was."Serial No.");
        if not Bulk.FindSet() then
            exit;
        repeat
            BulkLine.Get(Bulk."Activity Type", Bulk."No.", Bulk."Line No.");
            if Now."Lot No." <> BulkLine."Lot No." then begin
                BulkLine.Validate("Lot No.", Now."Lot No.");
                BulkLine.UpdateExpirationDate(BulkLine.FieldNo("Lot No."));
            end;
            if (Now."Serial No." <> BulkLine."Serial No.") and (BulkLine."Qty. (Base)" = 1) then begin
                BulkLine.Validate("Serial No.", Now."Serial No.");
                BulkLine.UpdateExpirationDate(BulkLine.FieldNo("Serial No."));
            end;
            BulkLine.Modify(true);
        until Bulk.Next() = 0;
    end;

    /// <summary>
    /// Take this part in another unit than the line says (a case where it said pieces, or the
    /// other way round) — what the Change Unit of Measure action does to a whole line.
    /// </summary>
    local procedure SetUnit(var Line: Record "Warehouse Activity Line"; UomCode: Code[10])
    var
        ItemUnitOfMeasure: Record "Item Unit of Measure";
        BinContent: Record "Bin Content";
        Changed: Record "Warehouse Activity Line";
        QtyBase: Decimal;
    begin
        if (UomCode = '') or (UomCode = Line."Unit of Measure Code") then
            exit;
        Line.TestField("Qty. Handled", 0);
        Line.TestField("Breakbulk No.", 0);
        ItemUnitOfMeasure.Get(Line."Item No.", UomCode);
        QtyBase := Line."Qty. Outstanding (Base)";
        if not BinContent.Get(Line."Location Code", Line."Bin Code", Line."Item No.", Line."Variant Code", UomCode) then
            Error(NotInUnitErr, Line."Item No.", UomCode, Line."Bin Code");
        if BinContent.CalcQtyAvailToTake(0) < QtyBase then
            Error(NotInUnitErr, Line."Item No.", UomCode, Line."Bin Code");
        SetQtyToHandleBase(Line, QtyBase);
        Changed := Line;
        Changed."Unit of Measure Code" := ItemUnitOfMeasure.Code;
        Changed."Qty. per Unit of Measure" := ItemUnitOfMeasure."Qty. per Unit of Measure";
        Changed.Validate("Unit of Measure Code");
        Changed.Validate(Quantity, QtyBase / ItemUnitOfMeasure."Qty. per Unit of Measure");
        Line.ChangeUOMCode(Line, Changed);
        Line.Get(Line."Activity Type", Line."No.", Line."Line No.");
    end;

    local procedure JsonInteger(Obj: JsonObject; Name: Text): Integer
    var
        Token: JsonToken;
    begin
        if Obj.Get(Name, Token) then
            if Token.IsValue() then
                if not Token.AsValue().IsNull() then
                    exit(Token.AsValue().AsInteger());
    end;

    local procedure JsonDecimal(Obj: JsonObject; Name: Text): Decimal
    var
        Token: JsonToken;
    begin
        if Obj.Get(Name, Token) then
            if Token.IsValue() then
                if not Token.AsValue().IsNull() then
                    exit(Token.AsValue().AsDecimal());
    end;

    local procedure JsonCode50(Obj: JsonObject; Name: Text): Code[50]
    var
        Token: JsonToken;
    begin
        if Obj.Get(Name, Token) then
            if Token.IsValue() then
                if not Token.AsValue().IsNull() then
                    exit(CopyStr(UpperCase(Token.AsValue().AsText().Trim()), 1, 50));
    end;

    local procedure JsonText(Obj: JsonObject; Name: Text): Text
    var
        Token: JsonToken;
    begin
        if Obj.Get(Name, Token) then
            if Token.IsValue() then
                if not Token.AsValue().IsNull() then
                    exit(Token.AsValue().AsText().Trim());
    end;

    local procedure JsonCode(Obj: JsonObject; Name: Text): Code[20]
    begin
        exit(CopyStr(JsonCode50(Obj, Name), 1, 20));
    end;

    /// <summary>
    /// When an order is in pieces and the bin holds cases, the pick carries a
    /// breakbulk pair in front of the pick line: take 1 case, place 12 pieces,
    /// both in the same bin. The picker does nothing for it, so Takt never
    /// shows it. Before registering, each pair is set to open exactly the
    /// units the confirmed picks need: a short or partial pick opens fewer
    /// cases, and a pick that was not confirmed opens none.
    /// Loose pieces already in the bin are used before a case is opened.
    /// </summary>
    local procedure SetBreakbulkQtyToHandle(WhseActivHeader: Record "Warehouse Activity Header")
    var
        PlaceLine: Record "Warehouse Activity Line";
        TakeLine: Record "Warehouse Activity Line";
        PickLine: Record "Warehouse Activity Line";
        Siblings: Record "Warehouse Activity Line";
        ConfirmedBase: Decimal;
        PickOutstandingBase: Decimal;
        OpenedOutstandingBase: Decimal;
        EarlierOpenedBase: Decimal;
        NeededBase: Decimal;
        UnitsToOpen: Decimal;
    begin
        PlaceLine.SetRange("Activity Type", WhseActivHeader.Type);
        PlaceLine.SetRange("No.", WhseActivHeader."No.");
        PlaceLine.SetFilter("Breakbulk No.", '<>0');
        PlaceLine.SetRange("Action Type", PlaceLine."Action Type"::Place);
        if not PlaceLine.FindSet() then
            exit;
        repeat
            // the pick lines this conversion feeds: same document line, bin, item and unit
            PickLine.Reset();
            FilterSameStock(PickLine, PlaceLine);
            PickLine.SetRange("Breakbulk No.", 0);
            PickLine.SetRange("Action Type", PickLine."Action Type"::Take);
            PickLine.CalcSums("Qty. to Handle (Base)", "Qty. Outstanding (Base)");
            ConfirmedBase := PickLine."Qty. to Handle (Base)";
            PickOutstandingBase := PickLine."Qty. Outstanding (Base)";

            // every conversion into that stock, and the ones written before this one
            Siblings.Reset();
            FilterSameStock(Siblings, PlaceLine);
            Siblings.SetFilter("Breakbulk No.", '<>0');
            Siblings.SetRange("Action Type", Siblings."Action Type"::Place);
            Siblings.CalcSums("Qty. Outstanding (Base)");
            OpenedOutstandingBase := Siblings."Qty. Outstanding (Base)";
            Siblings.SetFilter("Line No.", '<%1', PlaceLine."Line No.");
            Siblings.CalcSums("Qty. Outstanding (Base)");
            EarlierOpenedBase := Siblings."Qty. Outstanding (Base)";

            // loose pieces first, then earlier conversions, then this one
            NeededBase := ConfirmedBase - EarlierOpenedBase;
            if PickOutstandingBase > OpenedOutstandingBase then
                NeededBase -= PickOutstandingBase - OpenedOutstandingBase;
            if NeededBase < 0 then
                NeededBase := 0;
            if NeededBase > PlaceLine."Qty. Outstanding (Base)" then
                NeededBase := PlaceLine."Qty. Outstanding (Base)";

            TakeLine.Reset();
            TakeLine.SetRange("Activity Type", PlaceLine."Activity Type");
            TakeLine.SetRange("No.", PlaceLine."No.");
            TakeLine.SetRange("Breakbulk No.", PlaceLine."Breakbulk No.");
            TakeLine.SetRange("Action Type", TakeLine."Action Type"::Take);
            TakeLine.SetRange("Item No.", PlaceLine."Item No.");
            TakeLine.SetRange("Variant Code", PlaceLine."Variant Code");
            if TakeLine.FindFirst() and (TakeLine."Qty. per Unit of Measure" > 0) then begin
                // whole units only: a case is opened or it is not
                UnitsToOpen := Round(NeededBase / TakeLine."Qty. per Unit of Measure", 1, '>');
                if UnitsToOpen > TakeLine."Qty. Outstanding" then
                    UnitsToOpen := TakeLine."Qty. Outstanding";
                TakeLine.Validate("Qty. to Handle", UnitsToOpen);
                TakeLine.Modify(true);
                SetPlaceQty(PlaceLine."Activity Type", PlaceLine."No.", PlaceLine."Line No.", TakeLine."Qty. to Handle (Base)");
            end;
        until PlaceLine.Next() = 0;
    end;

    local procedure FilterSameStock(var WhseActivLine: Record "Warehouse Activity Line"; Like: Record "Warehouse Activity Line")
    begin
        WhseActivLine.SetRange("Activity Type", Like."Activity Type");
        WhseActivLine.SetRange("No.", Like."No.");
        WhseActivLine.SetRange("Whse. Document Type", Like."Whse. Document Type");
        WhseActivLine.SetRange("Whse. Document No.", Like."Whse. Document No.");
        WhseActivLine.SetRange("Whse. Document Line No.", Like."Whse. Document Line No.");
        WhseActivLine.SetRange("Bin Code", Like."Bin Code");
        WhseActivLine.SetRange("Item No.", Like."Item No.");
        WhseActivLine.SetRange("Variant Code", Like."Variant Code");
        WhseActivLine.SetRange("Unit of Measure Code", Like."Unit of Measure Code");
        WhseActivLine.SetRange("Lot No.", Like."Lot No.");
        WhseActivLine.SetRange("Serial No.", Like."Serial No.");
    end;

    local procedure SetPlaceQty(ActivityType: Enum "Warehouse Activity Type"; ActivityNo: Code[20]; LineNo: Integer; QtyBase: Decimal)
    var
        PlaceLine: Record "Warehouse Activity Line";
    begin
        // a separate record: the caller is looping over this line and must not lose its place
        PlaceLine.Get(ActivityType, ActivityNo, LineNo);
        if PlaceLine."Qty. per Unit of Measure" > 0 then
            PlaceLine.Validate("Qty. to Handle", QtyBase / PlaceLine."Qty. per Unit of Measure")
        else
            PlaceLine.Validate("Qty. to Handle", QtyBase);
        PlaceLine.Modify(true);
    end;

    /// <summary>
    /// Create a warehouse movement from one bin content to another bin
    /// through the movement worksheet — replenishment and re-slotting. The
    /// movement is created, not registered: a worker still confirms it.
    /// </summary>
    procedure CreateMovement(var BinContent: Record "Bin Content"; ToBinCode: Code[20]; Qty: Decimal)
    var
        ToBin: Record Bin;
        WhseWkshTemplate: Record "Whse. Worksheet Template";
        WhseWkshName: Record "Whse. Worksheet Name";
        WhseWkshLine: Record "Whse. Worksheet Line";
        LastLine: Record "Whse. Worksheet Line";
        CreateMovement: Report "Whse.-Source - Create Document";
        LineNo: Integer;
    begin
        if Qty <= 0 then
            Error(BadQtyErr);
        ToBin.Get(BinContent."Location Code", ToBinCode);
        WhseWkshTemplate.SetRange(Type, WhseWkshTemplate.Type::Movement);
        if not WhseWkshTemplate.FindFirst() then
            Error(NoWorksheetErr, BinContent."Location Code");
        WhseWkshName.SetRange("Worksheet Template Name", WhseWkshTemplate.Name);
        WhseWkshName.SetRange("Location Code", BinContent."Location Code");
        if not WhseWkshName.FindFirst() then
            Error(NoWorksheetErr, BinContent."Location Code");

        LastLine.SetRange("Worksheet Template Name", WhseWkshName."Worksheet Template Name");
        LastLine.SetRange(Name, WhseWkshName.Name);
        LastLine.SetRange("Location Code", WhseWkshName."Location Code");
        if LastLine.FindLast() then
            LineNo := LastLine."Line No." + 10000
        else
            LineNo := 10000;

        WhseWkshLine.Init();
        WhseWkshLine.Validate("Worksheet Template Name", WhseWkshName."Worksheet Template Name");
        WhseWkshLine.Validate(Name, WhseWkshName.Name);
        WhseWkshLine.Validate("Location Code", WhseWkshName."Location Code");
        WhseWkshLine.Validate("Line No.", LineNo);
        WhseWkshLine.Insert(true);
        WhseWkshLine.Validate("Item No.", BinContent."Item No.");
        WhseWkshLine.Validate("Variant Code", BinContent."Variant Code");
        WhseWkshLine.Validate("From Zone Code", BinContent."Zone Code");
        WhseWkshLine.Validate("From Bin Code", BinContent."Bin Code");
        WhseWkshLine.Validate("To Zone Code", ToBin."Zone Code");
        WhseWkshLine.Validate("To Bin Code", ToBin.Code);
        WhseWkshLine.Validate("Unit of Measure Code", BinContent."Unit of Measure Code");
        WhseWkshLine.Validate(Quantity, Qty);
        WhseWkshLine."Whse. Document Type" := WhseWkshLine."Whse. Document Type"::"Whse. Mov.-Worksheet";
        WhseWkshLine."Whse. Document No." := WhseWkshName.Name;
        WhseWkshLine."Whse. Document Line No." := WhseWkshLine."Line No.";
        WhseWkshLine.Modify(true);

        WhseWkshLine.SetRecFilter();
        CreateMovement.SetWhseWkshLine(WhseWkshLine);
        CreateMovement.SetHideValidationDialog(true);
        CreateMovement.UseRequestPage(false);
        CreateMovement.RunModal();
    end;

    var
        NothingToShipErr: Label 'Sales order %1 has nothing waiting for a warehouse shipment at location %2.', Comment = '%1 = order no., %2 = location code';
        NoOrdersErr: Label 'No sales orders were given.';
        HasPicksErr: Label 'Warehouse shipment %1 has open picks. Delete them first.', Comment = '%1 = shipment no.';
        PickedErr: Label 'Warehouse shipment %1 has picked or shipped quantities and is left alone.', Comment = '%1 = shipment no.';
        SandboxOnlyErr: Label 'This action only runs in a sandbox environment.';
        BadQtyErr: Label 'quantity must be positive.';
        NoWorksheetErr: Label 'Location %1 has no movement worksheet. Open the Movement Worksheet page once to create it.', Comment = '%1 = location code';
        NothingToPickErr: Label 'Warehouse shipment %1 has nothing left to pick.', Comment = '%1 = shipment no.';
        NothingToRegisterErr: Label 'Warehouse activity %1 has no Qty. to Handle to register.', Comment = '%1 = activity no.';
        BadPartsErr: Label 'The parts to register could not be read.';
        BadLinesErr: Label 'The lines to receive could not be read.';
        NothingToReceiveErr: Label 'Order %1 has nothing waiting to be received at location %2.', Comment = '%1 = order no., %2 = location code';
        NothingCountedErr: Label 'Nothing was counted for warehouse receipt %1.', Comment = '%1 = receipt no.';
        TooMuchReceivedErr: Label '%1 was counted but only %2 is outstanding for item %3 on order %4.', Comment = '%1 = counted (base), %2 = outstanding (base), %3 = item no., %4 = order no.';
        TrackingSourceErr: Label 'Lot and serial numbers can be received from Takt for purchase orders, sales return orders and inbound transfers only; %1 is none of these.', Comment = '%1 = source document no.';
        BadSourceErr: Label '%1 is not a document Takt can receive. Use purchase, transfer or return.', Comment = '%1 = the source document asked for';
        SayWhichErr: Label 'Item %1 on order %2 has lot or serial numbers for %3 in Business Central, and %4 was counted. Scan the numbers that arrived.', Comment = '%1 = item no., %2 = order no., %3 = tracked quantity (base), %4 = counted quantity (base)';
        TrackingQtyErr: Label 'Lot and serial numbers were given for %1, but %2 was counted for item %3 on order %4.', Comment = '%1 = tracked quantity (base), %2 = counted quantity (base), %3 = item no., %4 = order no.';
        NotShippedErr: Label '%1 of item %2 was not shipped on transfer order %3 in that quantity: %4 counted, %5 in transit.', Comment = '%1 = lot or serial number, %2 = item no., %3 = transfer order no., %4 = counted (base), %5 = in transit (base)';
        LotTxt: Label 'Lot %1', Comment = '%1 = lot no.';
        SerialTxt: Label 'Serial number %1', Comment = '%1 = serial no.';
        TooMuchErr: Label 'A part of %1 is more than the %2 still outstanding on line %4 of %3.', Comment = '%1 = part quantity (base), %2 = outstanding (base), %3 = activity no., %4 = line no.';
        NotInUnitErr: Label 'Item %1 is not held in %2 in bin %3 in that quantity.', Comment = '%1 = item no., %2 = unit of measure, %3 = bin code';
}
