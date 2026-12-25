codeunit 70000 "Takt Writeback"
{
    /// <summary>
    /// Reschedule a production order by validating its Due Date — runs the
    /// same AL validation as a planner editing the Released Production Order
    /// page (never writes SQL directly).
    /// </summary>
    procedure RescheduleProdOrder(var ProdOrder: Record "Production Order"; NewDueDate: Date)
    begin
        if NewDueDate = 0D then
            Error(EmptyDateErr);
        if not (ProdOrder.Status in [ProdOrder.Status::"Firm Planned", ProdOrder.Status::Released]) then
            Error(WrongStatusErr, ProdOrder."No.", ProdOrder.Status);
        ProdOrder.SetUpdateEndDate();
        ProdOrder.Validate("Due Date", NewDueDate);
        ProdOrder.Modify(true);
    end;

    /// <summary>
    /// Post an output journal line for a released production order operation —
    /// real per-run quantities from Takt Floor instead of blind backflush.
    /// Quantities only; times stay on routing standards unless RunMinutes > 0.
    /// </summary>
    procedure PostOutput(var ProdOrder: Record "Production Order"; OperationNo: Code[10]; OutputQty: Decimal; ScrapQty: Decimal; RunMinutes: Decimal)
    var
        ProdOrderLine: Record "Prod. Order Line";
        ProdOrderRtngLine: Record "Prod. Order Routing Line";
        ItemJnlLine: Record "Item Journal Line";
        ItemJnlPostLine: Codeunit "Item Jnl.-Post Line";
    begin
        if ProdOrder.Status <> ProdOrder.Status::Released then
            Error(OutputStatusErr, ProdOrder."No.", ProdOrder.Status);
        if (OutputQty = 0) and (ScrapQty = 0) then
            Error(EmptyQtyErr);
        ProdOrderLine.SetRange(Status, ProdOrder.Status);
        ProdOrderLine.SetRange("Prod. Order No.", ProdOrder."No.");
        ProdOrderLine.FindFirst();

        ItemJnlLine.Init();
        ItemJnlLine."Journal Template Name" := '';
        ItemJnlLine."Journal Batch Name" := '';
        ItemJnlLine.Validate("Entry Type", ItemJnlLine."Entry Type"::Output);
        ItemJnlLine.Validate("Posting Date", WorkDate());
        ItemJnlLine.Validate("Order Type", ItemJnlLine."Order Type"::Production);
        ItemJnlLine.Validate("Order No.", ProdOrder."No.");
        ItemJnlLine.Validate("Order Line No.", ProdOrderLine."Line No.");
        ItemJnlLine.Validate("Item No.", ProdOrderLine."Item No.");
        ItemJnlLine.Validate("Variant Code", ProdOrderLine."Variant Code");
        ItemJnlLine.Validate("Location Code", ProdOrderLine."Location Code");
        if ProdOrderLine."Bin Code" <> '' then
            ItemJnlLine.Validate("Bin Code", ProdOrderLine."Bin Code");
        if OperationNo <> '' then begin
            ProdOrderRtngLine.SetRange(Status, ProdOrder.Status);
            ProdOrderRtngLine.SetRange("Prod. Order No.", ProdOrder."No.");
            ProdOrderRtngLine.SetRange("Operation No.", OperationNo);
            ProdOrderRtngLine.FindFirst();
            ItemJnlLine.Validate("Routing No.", ProdOrderRtngLine."Routing No.");
            ItemJnlLine."Routing Reference No." := ProdOrderRtngLine."Routing Reference No.";
            ItemJnlLine.Validate("Operation No.", OperationNo);
            ItemJnlLine.Validate(Type, ProdOrderRtngLine.Type);
            ItemJnlLine.Validate("No.", ProdOrderRtngLine."No.");
        end;
        ItemJnlLine.Validate("Output Quantity", OutputQty);
        ItemJnlLine.Validate("Scrap Quantity", ScrapQty);
        if RunMinutes > 0 then
            ItemJnlLine.Validate("Run Time", RunMinutes);
        ItemJnlLine."Document No." := ProdOrder."No.";
        ItemJnlPostLine.Run(ItemJnlLine);
    end;

    /// <summary>
    /// Update one master routing line's setup/run time from measured floor
    /// actuals. Reopens a certified routing, edits, recertifies — the same
    /// steps an engineer performs manually. Times are in the line's own UoM.
    /// </summary>
    procedure UpdateRoutingTimes(var RtngLine: Record "Routing Line"; NewSetupTime: Decimal; NewRunTime: Decimal)
    var
        RtngHeader: Record "Routing Header";
        WasCertified: Boolean;
    begin
        RtngHeader.Get(RtngLine."Routing No.");
        WasCertified := RtngHeader.Status = RtngHeader.Status::Certified;
        if WasCertified then begin
            RtngHeader.Validate(Status, RtngHeader.Status::"Under Development");
            RtngHeader.Modify(true);
            RtngLine.Get(RtngLine."Routing No.", RtngLine."Version Code", RtngLine."Operation No.");
        end;
        if NewSetupTime >= 0 then
            RtngLine.Validate("Setup Time", NewSetupTime);
        if NewRunTime >= 0 then
            RtngLine.Validate("Run Time", NewRunTime);
        RtngLine.Modify(true);
        if WasCertified then begin
            RtngHeader.Validate(Status, RtngHeader.Status::Certified);
            RtngHeader.Modify(true);
        end;
    end;

    /// <summary>
    /// Create a Firm Planned production order for an item — used by Takt
    /// Planner to turn an approved proposal into a real BC document. Runs
    /// the same refresh as Create Prod. Order from the item card.
    /// </summary>
    procedure CreateProdOrderForItem(var Item: Record Item; Quantity: Decimal; DueDate: Date): Code[20]
    begin
        exit(CreateProdOrderAt(Item, Quantity, DueDate, ''));
    end;

    /// <summary>
    /// The same, at a location: the order's lines and components are built there.
    /// </summary>
    procedure CreateProdOrderAt(var Item: Record Item; Quantity: Decimal; DueDate: Date; LocationCode: Code[10]): Code[20]
    var
        ProdOrder: Record "Production Order";
        CreateProdOrderLines: Codeunit "Create Prod. Order Lines";
    begin
        if Quantity <= 0 then
            Error(BadQtyErr);
        if DueDate = 0D then
            Error(EmptyDateErr);
        if Item."Replenishment System" <> Item."Replenishment System"::"Prod. Order" then
            Error(NotProdItemErr, Item."No.");
        ProdOrder.Init();
        ProdOrder.Status := ProdOrder.Status::"Firm Planned";
        ProdOrder."No." := '';
        // The ending date is taken from the due date when the order is inserted. Validating the
        // due date afterwards, from code, leaves it at today: the order would be scheduled to
        // end now and ask for its components in the past.
        ProdOrder."Due Date" := DueDate;
        ProdOrder.Insert(true);
        ProdOrder.Validate("Source Type", ProdOrder."Source Type"::Item);
        ProdOrder.Validate("Source No.", Item."No.");
        if LocationCode <> '' then
            ProdOrder.Validate("Location Code", LocationCode);
        ProdOrder.Validate(Quantity, Quantity);
        ProdOrder.SetUpdateEndDate();
        ProdOrder.Validate("Due Date", DueDate);
        ProdOrder.Modify(true);
        CreateProdOrderLines.Copy(ProdOrder, 1, '', false); // 1 = backward from due date
        exit(ProdOrder."No.");
    end;

    /// <summary>
    /// A new quantity for a production order that is not on the floor yet. The lines,
    /// routing and components are rebuilt from the new quantity, as Refresh does.
    /// </summary>
    procedure ChangeProdOrderQty(var ProdOrder: Record "Production Order"; NewQuantity: Decimal)
    var
        CreateProdOrderLines: Codeunit "Create Prod. Order Lines";
    begin
        if NewQuantity <= 0 then
            Error(BadQtyErr);
        if not (ProdOrder.Status in [ProdOrder.Status::Planned, ProdOrder.Status::"Firm Planned"]) then
            Error(NotOnFloorErr, ProdOrder."No.", ProdOrder.Status);
        ProdOrder.Validate(Quantity, NewQuantity);
        ProdOrder.Modify(true);
        CreateProdOrderLines.Copy(ProdOrder, 1, '', false);
    end;

    /// <summary>
    /// Deletes a production order that is not on the floor yet.
    /// </summary>
    procedure CancelProdOrder(var ProdOrder: Record "Production Order")
    begin
        if not (ProdOrder.Status in [ProdOrder.Status::Planned, ProdOrder.Status::"Firm Planned"]) then
            Error(NotOnFloorErr, ProdOrder."No.", ProdOrder.Status);
        ProdOrder.Delete(true);
    end;

    /// <summary>
    /// A new expected receipt date on a purchase order line.
    /// </summary>
    procedure ReschedulePurchLine(var PurchLine: Record "Purchase Line"; NewDate: Date)
    begin
        if NewDate = 0D then
            Error(EmptyDateErr);
        PurchLine.Validate("Expected Receipt Date", NewDate);
        PurchLine.Modify(true);
    end;

    /// <summary>
    /// A new quantity on a purchase order line. A released order is reopened for the
    /// change and released again, as a buyer would do it.
    /// </summary>
    procedure ChangePurchLineQty(var PurchLine: Record "Purchase Line"; NewQuantity: Decimal)
    var
        PurchHeader: Record "Purchase Header";
        Released: Boolean;
    begin
        if NewQuantity <= 0 then
            Error(BadQtyErr);
        if NewQuantity < PurchLine."Quantity Received" then
            Error(BelowReceivedErr, PurchLine."Document No.", PurchLine."Quantity Received");
        Released := ReopenPurchOrder(PurchLine, PurchHeader);
        PurchLine.Validate(Quantity, NewQuantity);
        PurchLine.Modify(true);
        ReleasePurchOrder(PurchHeader, Released);
    end;

    /// <summary>
    /// Calls off what is still to come on a purchase order line. An order with no line left
    /// is deleted, as a buyer would; one that was released is released again only when it
    /// still has something on it.
    /// </summary>
    procedure CancelPurchLine(var PurchLine: Record "Purchase Line")
    var
        PurchHeader: Record "Purchase Header";
        Rest: Record "Purchase Line";
        Released: Boolean;
    begin
        Released := ReopenPurchOrder(PurchLine, PurchHeader);
        if (PurchLine."Quantity Received" = 0) and (PurchLine."Quantity Invoiced" = 0) then
            PurchLine.Delete(true)
        else begin
            PurchLine.Validate(Quantity, PurchLine."Quantity Received");
            PurchLine.Modify(true);
        end;
        Rest.SetRange("Document Type", PurchHeader."Document Type");
        Rest.SetRange("Document No.", PurchHeader."No.");
        if Rest.IsEmpty() then begin
            PurchHeader.Find();
            PurchHeader.Delete(true);
            exit;
        end;
        Rest.SetFilter(Quantity, '<>0');
        if not Rest.IsEmpty() then
            ReleasePurchOrder(PurchHeader, Released);
    end;

    /// <summary>
    /// A purchase order line for an item: on DocumentNo when given, otherwise on a new
    /// order for the vendor.
    /// </summary>
    procedure CreatePurchLine(var Item: Record Item; VendorNo: Code[20]; Quantity: Decimal; ExpectedDate: Date; LocationCode: Code[10]; DocumentNo: Code[20]; var PurchLine: Record "Purchase Line")
    var
        PurchHeader: Record "Purchase Header";
        Last: Record "Purchase Line";
        Released: Boolean;
    begin
        if Quantity <= 0 then
            Error(BadQtyErr);
        if DocumentNo <> '' then begin
            PurchHeader.Get(PurchHeader."Document Type"::Order, DocumentNo);
            if PurchHeader.Status = PurchHeader.Status::Released then begin
                ReleasePurchDoc.PerformManualReopen(PurchHeader);
                Released := true;
            end;
        end else begin
            if VendorNo = '' then
                VendorNo := Item."Vendor No.";
            if VendorNo = '' then
                Error(NoVendorErr, Item."No.");
            PurchHeader.Init();
            PurchHeader."Document Type" := PurchHeader."Document Type"::Order;
            PurchHeader."No." := '';
            PurchHeader.Insert(true);
            PurchHeader.Validate("Buy-from Vendor No.", VendorNo);
            if LocationCode <> '' then
                PurchHeader.Validate("Location Code", LocationCode);
            PurchHeader.Modify(true);
        end;
        Last.SetRange("Document Type", PurchHeader."Document Type");
        Last.SetRange("Document No.", PurchHeader."No.");
        if not Last.FindLast() then
            Last."Line No." := 0;
        PurchLine.Init();
        PurchLine."Document Type" := PurchHeader."Document Type";
        PurchLine."Document No." := PurchHeader."No.";
        PurchLine."Line No." := Last."Line No." + 10000;
        PurchLine.Insert(true);
        PurchLine.Validate(Type, PurchLine.Type::Item);
        PurchLine.Validate("No.", Item."No.");
        if LocationCode <> '' then
            PurchLine.Validate("Location Code", LocationCode);
        PurchLine.Validate("Unit of Measure Code", Item."Base Unit of Measure");
        PurchLine.Validate(Quantity, Quantity);
        if ExpectedDate <> 0D then
            PurchLine.Validate("Expected Receipt Date", ExpectedDate);
        PurchLine.Modify(true);
        ReleasePurchOrder(PurchHeader, Released);
    end;

    /// <summary>
    /// A transfer order for an item. The in-transit location comes from the transfer
    /// route, or is the first one the company has; without any it is a direct transfer.
    /// </summary>
    procedure CreateTransferOrder(var Item: Record Item; FromCode: Code[10]; ToCode: Code[10]; Quantity: Decimal; ShipmentDate: Date; var TransferLine: Record "Transfer Line")
    var
        TransferHeader: Record "Transfer Header";
        InTransit: Record Location;
    begin
        if Quantity <= 0 then
            Error(BadQtyErr);
        if (FromCode = '') or (ToCode = '') or (FromCode = ToCode) then
            Error(BadRouteErr);
        TransferHeader.Init();
        TransferHeader."No." := '';
        TransferHeader.Insert(true);
        TransferHeader.Validate("Transfer-from Code", FromCode);
        TransferHeader.Validate("Transfer-to Code", ToCode);
        if TransferHeader."In-Transit Code" = '' then begin
            InTransit.SetRange("Use As In-Transit", true);
            if InTransit.FindFirst() then
                TransferHeader.Validate("In-Transit Code", InTransit.Code)
            else
                TransferHeader.Validate("Direct Transfer", true);
        end;
        if ShipmentDate <> 0D then
            TransferHeader.Validate("Shipment Date", ShipmentDate);
        TransferHeader.Modify(true);
        TransferLine.Init();
        TransferLine."Document No." := TransferHeader."No.";
        TransferLine."Line No." := 10000;
        TransferLine.Insert(true);
        TransferLine.Validate("Item No.", Item."No.");
        TransferLine.Validate(Quantity, Quantity);
        TransferLine.Modify(true);
    end;

    local procedure ReopenPurchOrder(var PurchLine: Record "Purchase Line"; var PurchHeader: Record "Purchase Header"): Boolean
    begin
        PurchHeader.Get(PurchLine."Document Type", PurchLine."Document No.");
        if PurchHeader.Status <> PurchHeader.Status::Released then
            exit(false);
        ReleasePurchDoc.PerformManualReopen(PurchHeader);
        PurchLine.Find();
        exit(true);
    end;

    local procedure ReleasePurchOrder(var PurchHeader: Record "Purchase Header"; WasReleased: Boolean)
    begin
        if not WasReleased then
            exit;
        PurchHeader.Find();
        ReleasePurchDoc.PerformManualRelease(PurchHeader);
    end;

    var
        ReleasePurchDoc: Codeunit "Release Purchase Document";
        BadRouteErr: Label 'A transfer needs two different locations.';
        BelowReceivedErr: Label 'Purchase order %1: %2 has already been received on this line.', Comment = '%1 = order no., %2 = quantity received';
        NoVendorErr: Label 'Item %1 has no vendor.', Comment = '%1 = item no.';
        NotOnFloorErr: Label 'Production order %1 is %2; only Planned or Firm Planned orders can be changed or deleted here.', Comment = '%1 = order no., %2 = status';
        BadQtyErr: Label 'quantity must be positive.';
        EmptyDateErr: Label 'newDueDate must be a valid date.';
        EmptyQtyErr: Label 'Provide an output quantity and/or a scrap quantity.';
        NotProdItemErr: Label 'Item %1 is not replenished by production order.', Comment = '%1 = item no.';
        OutputStatusErr: Label 'Production order %1 has status %2; output can only be posted to Released orders.', Comment = '%1 = order no., %2 = status';
        WrongStatusErr: Label 'Production order %1 has status %2; only Firm Planned or Released orders can be rescheduled.', Comment = '%1 = order no., %2 = status';
}
