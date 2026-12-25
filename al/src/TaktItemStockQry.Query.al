/// <summary>
/// What is on hand, by item, location and lot, with the lot's expiration date: the open
/// item ledger entries added up. Takt Planner plans each location from its own stock and
/// leaves out a lot that expires before it is needed.
/// </summary>
query 70050 "Takt Item Stock Qry"
{
    QueryType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktItemStock';
    EntitySetName = 'taktItemStocks';

    elements
    {
        dataitem(itemLedgerEntry; "Item Ledger Entry")
        {
            DataItemTableFilter = Open = const(true);

            column(itemNo; "Item No.") { }
            column(locationCode; "Location Code") { }
            column(variantCode; "Variant Code") { }
            column(lotNo; "Lot No.") { }
            column(expirationDate; "Expiration Date") { }
            column(remainingQuantity; "Remaining Quantity")
            {
                Method = Sum;
            }
        }
    }
}
