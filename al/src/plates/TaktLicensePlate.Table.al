table 70000 "Takt License Plate"
{
    // A pallet, carton or tote and where it is. Takt Warehouse keeps the plates and mirrors them
    // here, so they can be seen in Business Central and taken back if Takt's own store is lost.
    // Takt is the only writer: the pages over this table are read-only. A plate says which of the
    // stock in a bin stands together; it is not a stock figure and nothing posts from it.
    Caption = 'Takt License Plate';
    DataClassification = CustomerContent;
    LookupPageId = "Takt License Plates";
    DrillDownPageId = "Takt License Plates";

    fields
    {
        field(1; "No."; Code[20])
        {
            Caption = 'No.';
            NotBlank = true;
        }
        field(2; "Location Code"; Code[10])
        {
            Caption = 'Location Code';
            TableRelation = Location;
        }
        field(3; "Bin Code"; Code[20])
        {
            Caption = 'Bin Code';
            TableRelation = Bin.Code where("Location Code" = field("Location Code"));
            ValidateTableRelation = false;
        }
        field(4; Kind; Enum "Takt Plate Kind")
        {
            Caption = 'Kind';
        }
        field(5; Status; Enum "Takt Plate Status")
        {
            Caption = 'Status';
        }
        field(6; "Parent No."; Code[20])
        {
            Caption = 'Stands On';
            TableRelation = "Takt License Plate";
            ValidateTableRelation = false;
        }
        field(7; "Source Type"; Text[20])
        {
            Caption = 'Source Type';
        }
        field(8; "Source No."; Code[20])
        {
            Caption = 'Source No.';
        }
        field(9; "Created By"; Code[50])
        {
            Caption = 'Created By';
        }
        field(10; "Created At"; DateTime)
        {
            Caption = 'Created At';
        }
        field(11; "Updated At"; DateTime)
        {
            Caption = 'Updated At';
        }
        field(20; "No. of Lines"; Integer)
        {
            Caption = 'No. of Lines';
            FieldClass = FlowField;
            CalcFormula = count("Takt License Plate Line" where("Plate No." = field("No.")));
            Editable = false;
        }
        field(21; "Quantity (Base)"; Decimal)
        {
            Caption = 'Quantity (Base)';
            FieldClass = FlowField;
            CalcFormula = sum("Takt License Plate Line"."Quantity (Base)" where("Plate No." = field("No.")));
            DecimalPlaces = 0 : 5;
            Editable = false;
        }
        field(22; "Plates On It"; Integer)
        {
            Caption = 'Plates On It';
            FieldClass = FlowField;
            CalcFormula = count("Takt License Plate" where("Parent No." = field("No.")));
            Editable = false;
        }
    }

    keys
    {
        key(PK; "No.")
        {
            Clustered = true;
        }
        key(Bin; "Location Code", "Bin Code", Status) { }
        key(Parent; "Parent No.") { }
        key(Source; "Source No.") { }
    }

    fieldgroups
    {
        fieldgroup(DropDown; "No.", Kind, Status, "Bin Code") { }
    }

    trigger OnDelete()
    var
        Line: Record "Takt License Plate Line";
    begin
        Line.SetRange("Plate No.", "No.");
        Line.DeleteAll();
    end;
}
