page 70044 "Takt License Plate"
{
    Caption = 'Takt License Plate';
    PageType = Card;
    ApplicationArea = All;
    UsageCategory = None;
    SourceTable = "Takt License Plate";
    Editable = false;
    InsertAllowed = false;
    ModifyAllowed = false;
    DeleteAllowed = false;

    layout
    {
        area(Content)
        {
            group(General)
            {
                Caption = 'General';
                field("No."; Rec."No.") { ToolTip = 'The number on the plate''s label.'; }
                field(Kind; Rec.Kind) { ToolTip = 'Whether it is a pallet, a carton or a tote.'; }
                field(Status; Rec.Status) { ToolTip = 'Where the plate is in its life: stored in a bin, staged for shipping, shipped, and so on.'; }
                field("Location Code"; Rec."Location Code") { ToolTip = 'The location the plate is at.'; }
                field("Bin Code"; Rec."Bin Code") { ToolTip = 'The bin the plate stands in.'; }
                field("Parent No."; Rec."Parent No.") { ToolTip = 'The plate this one stands on.'; }
                field("Source Type"; Rec."Source Type") { ToolTip = 'What kind of order the plate belongs to.'; }
                field("Source No."; Rec."Source No.") { ToolTip = 'The order the plate was received from or is being shipped for.'; }
                field("Quantity (Base)"; Rec."Quantity (Base)") { ToolTip = 'The total quantity on the plate, in base units of measure.'; }
                field("Created By"; Rec."Created By") { ToolTip = 'The badge of the worker who created the plate in Takt.'; }
                field("Created At"; Rec."Created At") { ToolTip = 'When the plate was created.'; }
                field("Updated At"; Rec."Updated At") { ToolTip = 'When Takt last changed the plate.'; }
            }
            part(Lines; "Takt License Plate Lines")
            {
                Caption = 'On This Plate';
                SubPageLink = "Plate No." = field("No.");
            }
            part(OnIt; "Takt License Plates Part")
            {
                Caption = 'Plates Standing On It';
                SubPageLink = "Parent No." = field("No.");
            }
        }
    }
}
