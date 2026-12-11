"""Invoice amounts read from real-world layouts: GST tables, CGST+SGST, label and figure on separate lines."""
from services.billing_invoices import amounts, suggestions


def test_gst_table_row_with_figure_at_line_end():
    text = ("TAX INVOICE\nInvoice No. : FT/2026-27/0142   Dated: 05-Nov-2026\n1 Azure Consumption Oct-2026 998315 1 1,00,000.00 1,00,000.00\n"
            "Taxable Value 1,00,000.00\nIGST @ 18% 18,000.00\nTotal 1 1,18,000.00\nAmount Chargeable (in words)\nINR One Lakh Eighteen Thousand Only")
    assert suggestions(text) == {'invoice_number': 'FT/2026-27/0142', 'net_amount': '100000.00', 'tax_amount': '18000.00', 'total_amount': '118000.00', 'currency': 'INR'}


def test_cgst_sgst_added_and_grand_total():
    got = amounts("Sub Total 45,500.00\nCGST 9% 4,095.00\nSGST 9% 4,095.00\nGrand Total ₹ 53,690.00")
    assert got == {'net_amount': '45500.00', 'tax_amount': '8190.00', 'total_amount': '53690.00'}


def test_figure_on_next_line_and_ids_ignored():
    got = suggestions("Bill No: 7781\nTotal Invoice Value (INR)\n2,36,000.00\nGSTIN 06ABCDE1234F1Z5\nPhone 9876543210")
    assert got['total_amount'] == '236000.00' and got['invoice_number'] == '7781' and 'net_amount' not in got


def test_net_worked_out_from_total_minus_tax():
    assert amounts("Total Tax Amount 1,800.00\nTotal Amount Payable 11,800.00") == {'net_amount': '10000.00', 'tax_amount': '1800.00', 'total_amount': '11800.00'}


def test_mail_body_style_sentence():
    assert amounts("Please find attached invoice. Invoice amount INR 1,18,000")['total_amount'] == '118000.00'


def test_percentages_and_years_are_not_amounts():
    assert amounts("Total Tax 18%\nInvoice Total 2026") == {}


def test_total_without_label_uses_largest_currency_figure():
    from services.billing_invoices import amounts
    text = "Azure plan November\nPhone 98765 43210\nCharges ₹ 1,200.00\nService fee Rs. 18,450.50\nThank you"
    assert amounts(text)['total_amount'] == '18450.50'
