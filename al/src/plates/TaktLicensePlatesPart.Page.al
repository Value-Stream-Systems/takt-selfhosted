page 70048 "Takt License Plates Part"
{
    Caption = 'Takt License Plates';
    PageType = ListPart;
    ApplicationArea = All;
    SourceTable = "Takt License Plate";
    Editable = false;
    InsertAllowed = false;
    ModifyAllowed = false;
    DeleteAllowed = false;

    layout
    {
        area(Content)
        {
            repeater(Plates)
            {
                field("No."; Rec."No.") { ToolTip = 'The number on the plate''s label.'; }
                field(Kind; Rec.Kind) { ToolTip = 'Whether it is a pallet, a carton or a tote.'; }
                field(Status; Rec.Status) { ToolTip = 'Where the plate is in its life.'; }
                field("Quantity (Base)"; Rec."Quantity (Base)") { ToolTip = 'The total quantity on the plate, in base units of measure.'; }
            }
        }
    }
}
