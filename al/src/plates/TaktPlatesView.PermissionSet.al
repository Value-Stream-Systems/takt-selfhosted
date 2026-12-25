permissionset 70001 "Takt Plates View"
{
    // For Business Central users who want to look at the license plates Takt Warehouse mirrors.
    Caption = 'Takt License Plates - View';
    Assignable = true;

    Permissions =
        page "Takt License Plates" = X,
        page "Takt License Plate" = X,
        page "Takt License Plate Lines" = X,
        page "Takt License Plates Part" = X,
        table "Takt License Plate" = X,
        table "Takt License Plate Line" = X,
        tabledata "Takt License Plate" = R,
        tabledata "Takt License Plate Line" = R;
}
