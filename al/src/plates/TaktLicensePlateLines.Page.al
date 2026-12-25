page 70045 "Takt License Plate Lines"
{
    Caption = 'Takt License Plate Lines';
    PageType = ListPart;
    ApplicationArea = All;
    SourceTable = "Takt License Plate Line";
    Editable = false;
    InsertAllowed = false;
    ModifyAllowed = false;
    DeleteAllowed = false;

    layout
    {
        area(Content)
        {
            repeater(Lines)
            {
                field("Item No."; Rec."Item No.") { ToolTip = 'The item on the plate.'; }
                field(Description; Rec.Description) { ToolTip = 'The item''s description.'; }
                field("Lot No."; Rec."Lot No.") { ToolTip = 'The lot, for an item that is tracked by lot.'; }
                field("Serial No."; Rec."Serial No.") { ToolTip = 'The serial number, for an item that is tracked by serial number.'; }
                field("Expiration Date"; Rec."Expiration Date") { ToolTip = 'When the lot expires.'; }
                field("Quantity (Base)"; Rec."Quantity (Base)") { ToolTip = 'How much of the item is on the plate, in its base unit of measure.'; }
                field("Base Unit of Measure"; Rec."Base Unit of Measure") { ToolTip = 'The item''s base unit of measure.'; }
            }
        }
    }
}
