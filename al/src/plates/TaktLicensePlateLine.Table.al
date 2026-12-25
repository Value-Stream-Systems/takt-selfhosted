table 70001 "Takt License Plate Line"
{
    // What stands on a license plate: an item, with its lot or serial number where it has one.
    Caption = 'Takt License Plate Line';
    DataClassification = CustomerContent;

    fields
    {
        field(1; "Plate No."; Code[20])
        {
            Caption = 'Plate No.';
            TableRelation = "Takt License Plate";
        }
        field(2; "Line No."; Integer)
        {
            Caption = 'Line No.';
        }
        field(3; "Item No."; Code[20])
        {
            Caption = 'Item No.';
            TableRelation = Item;
            ValidateTableRelation = false;
        }
        field(4; "Lot No."; Code[50])
        {
            Caption = 'Lot No.';
        }
        field(5; "Serial No."; Code[50])
        {
            Caption = 'Serial No.';
        }
        field(6; "Expiration Date"; Date)
        {
            Caption = 'Expiration Date';
        }
        field(7; "Quantity (Base)"; Decimal)
        {
            Caption = 'Quantity (Base)';
            DecimalPlaces = 0 : 5;
        }
        field(20; Description; Text[100])
        {
            Caption = 'Description';
            FieldClass = FlowField;
            CalcFormula = lookup(Item.Description where("No." = field("Item No.")));
            Editable = false;
        }
        field(21; "Base Unit of Measure"; Code[10])
        {
            Caption = 'Base Unit of Measure';
            FieldClass = FlowField;
            CalcFormula = lookup(Item."Base Unit of Measure" where("No." = field("Item No.")));
            Editable = false;
        }
        field(22; "Location Code"; Code[10])
        {
            Caption = 'Location Code';
            FieldClass = FlowField;
            CalcFormula = lookup("Takt License Plate"."Location Code" where("No." = field("Plate No.")));
            Editable = false;
        }
        field(23; "Bin Code"; Code[20])
        {
            Caption = 'Bin Code';
            FieldClass = FlowField;
            CalcFormula = lookup("Takt License Plate"."Bin Code" where("No." = field("Plate No.")));
            Editable = false;
        }
        field(24; "Plate Status"; Enum "Takt Plate Status")
        {
            Caption = 'Plate Status';
            FieldClass = FlowField;
            CalcFormula = lookup("Takt License Plate".Status where("No." = field("Plate No.")));
            Editable = false;
        }
    }

    keys
    {
        key(PK; "Plate No.", "Line No.")
        {
            Clustered = true;
        }
        key(Item; "Item No.", "Lot No.", "Serial No.") { }
    }
}
