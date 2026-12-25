tableextension 70000 "Takt Customer Ext" extends Customer
{
    fields
    {
        field(70000; "Takt Tier"; Code[1])
        {
            Caption = 'Takt Tier';
            DataClassification = CustomerContent;

            trigger OnValidate()
            var
                InvalidTierErr: Label 'Takt Tier must be blank or one of X, A, B, C, D (X = highest priority).';
            begin
                if not ("Takt Tier" in ['', 'X', 'A', 'B', 'C', 'D']) then
                    Error(InvalidTierErr);
            end;
        }
    }
}
