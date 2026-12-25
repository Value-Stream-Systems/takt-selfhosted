pageextension 70000 "Takt Customer Card Ext" extends "Customer Card"
{
    layout
    {
        addlast(General)
        {
            field("Takt Tier"; Rec."Takt Tier")
            {
                ApplicationArea = All;
                ToolTip = 'Specifies the Takt scheduling priority tier for this customer: X (highest), A, B, C, D, or blank. Used by the Takt customer-tier scheduling strategy.';
            }
        }
    }
}
