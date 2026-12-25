query 70009 "Takt Sales Line Qry"
{
    QueryType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktSalesLine';
    EntitySetName = 'taktSalesLines';

    elements
    {
        dataitem(salesHeader; "Sales Header")
        {
            DataItemTableFilter = "Document Type" = const(Order);

            column(customerName; "Sell-to Customer Name") { }
            column(sellToCustomerNo; "Sell-to Customer No.") { }

            dataitem(customer; Customer)
            {
                DataItemLink = "No." = salesHeader."Sell-to Customer No.";
                SqlJoinType = LeftOuterJoin;

                column(customerTier; "Takt Tier") { }

                dataitem(salesLine; "Sales Line")
                {
                    DataItemLink = "Document Type" = salesHeader."Document Type",
                                   "Document No." = salesHeader."No.";
                    SqlJoinType = InnerJoin;
                    DataItemTableFilter = Type = const(Item);

                    column(documentNo; "Document No.") { }
                    column(lineNo; "Line No.") { }
                    column(itemNo; "No.") { }
                    column(description; Description) { }
                    column(outstandingQty; "Outstanding Quantity") { }
                    column(shipmentDate; "Shipment Date") { }
                    column(outstandingAmount; "Outstanding Amount") { }
                    column(locationCode; "Location Code") { }
                }
            }
        }
    }
}
