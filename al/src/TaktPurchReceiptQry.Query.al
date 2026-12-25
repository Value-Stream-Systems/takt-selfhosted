query 70013 "Takt Purch Receipt Qry"
{
    QueryType = API;
    APIPublisher = 'vss';
    APIGroup = 'takt';
    APIVersion = 'v1.0';
    EntityName = 'taktPurchReceiptLine';
    EntitySetName = 'taktPurchReceiptLines';

    elements
    {
        dataitem(rcptHeader; "Purch. Rcpt. Header")
        {
            column(orderDate; "Order Date") { }
            column(vendorNo; "Buy-from Vendor No.") { }

            dataitem(rcptLine; "Purch. Rcpt. Line")
            {
                DataItemLink = "Document No." = rcptHeader."No.";
                SqlJoinType = InnerJoin;
                DataItemTableFilter = Type = const(Item);

                column(documentNo; "Document No.") { }
                column(lineNo; "Line No.") { }
                column(itemNo; "No.") { }
                column(quantity; Quantity) { }
                column(postingDate; "Posting Date") { }
            }
        }
    }
}
