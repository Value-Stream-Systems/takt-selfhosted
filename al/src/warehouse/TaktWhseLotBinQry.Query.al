/// <summary>
/// Stock by lot and serial number in each bin. Business Central keeps no such table: bin
/// contents carry no tracking, so this is the warehouse entries added up, the same way the
/// Lot Numbers by Bin factbox does it.
/// </summary>
query 70035 "Takt Whse Lot Bin Qry"
{
    QueryType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktWhseLotBin';
    EntitySetName = 'taktWhseLotBins';

    elements
    {
        dataitem(whseEntry; "Warehouse Entry")
        {
            column(locationCode; "Location Code") { }
            column(itemNo; "Item No.") { }
            column(variantCode; "Variant Code") { }
            column(binCode; "Bin Code") { }
            column(lotNo; "Lot No.") { }
            column(serialNo; "Serial No.") { }
            column(packageNo; "Package No.") { }
            // a grouping column: entries of one lot that disagree on the date come back as separate rows
            column(expirationDate; "Expiration Date") { }
            column(qtyBase; "Qty. (Base)")
            {
                ColumnFilter = qtyBase = filter(<> 0);
                Method = Sum;
            }
        }
    }
}
