page 70043 "Takt License Plates"
{
    // Read-only: Takt Warehouse keeps the plates and mirrors them here.
    Caption = 'Takt License Plates';
    PageType = List;
    ApplicationArea = All;
    UsageCategory = Lists;
    SourceTable = "Takt License Plate";
    CardPageId = "Takt License Plate";
    Editable = false;
    InsertAllowed = false;
    ModifyAllowed = false;
    DeleteAllowed = false;
    SourceTableView = where(Status = filter(<> Closed & <> Shipped));
    AboutTitle = 'License plates';
    AboutText = 'Pallets, cartons and totes that Takt Warehouse tracks, with the bin each one is in and what stands on it. They are kept in Takt and shown here; clear the filter on Status to see the ones that have shipped or been emptied.';

    layout
    {
        area(Content)
        {
            repeater(Plates)
            {
                field("No."; Rec."No.") { ToolTip = 'The number on the plate''s label. Eighteen digits is a shipping container code (SSCC).'; }
                field(Kind; Rec.Kind) { ToolTip = 'Whether it is a pallet, a carton or a tote.'; }
                field(Status; Rec.Status) { ToolTip = 'Stored: in a bin. Staged: picked and waiting to ship. Open: being filled on the dock, not received yet. Missing: not found at a count.'; }
                field("Location Code"; Rec."Location Code") { ToolTip = 'The location the plate is at.'; }
                field("Bin Code"; Rec."Bin Code") { ToolTip = 'The bin the plate stands in.'; }
                field("Parent No."; Rec."Parent No.") { ToolTip = 'The plate this one stands on, for a carton on a pallet.'; }
                field("No. of Lines"; Rec."No. of Lines") { ToolTip = 'How many item lines the plate holds itself.'; }
                field("Quantity (Base)"; Rec."Quantity (Base)") { ToolTip = 'The total quantity on the plate, in base units of measure.'; }
                field("Plates On It"; Rec."Plates On It") { ToolTip = 'How many other plates stand on this one.'; }
                field("Source No."; Rec."Source No.") { ToolTip = 'The order the plate was received from or is being shipped for.'; }
                field("Updated At"; Rec."Updated At") { ToolTip = 'When Takt last changed the plate.'; }
            }
        }
    }
}
