"""Invoice amounts read from real-world layouts: GST tables, CGST+SGST, label and figure on separate lines."""
import pytest

from services import billing_invoices as invoices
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


def test_crowded_row_is_corrected_from_figures_that_add_up():
    # The HSN table's last column (total tax) sits on the taxable line.
    text = "Taxable Value 1,00,000.00 9% 9,000.00 9% 9,000.00 18,000.00\nTotal 1,18,000.00"
    assert amounts(text) == {'net_amount': '100000.00', 'tax_amount': '18000.00', 'total_amount': '118000.00'}


def test_amounts_are_not_changed_without_support_in_the_document():
    # Unusual charge: does not match a GST rate, so the labelled figures stay.
    assert amounts("Sub Total 1,000.00\nTotal Tax 55.00\nGrand Total 1,300.00") == {'net_amount': '1000.00', 'tax_amount': '55.00', 'total_amount': '1300.00'}


def test_invoice_number_in_a_header_row_and_month_in_words():
    got = suggestions("Invoice No. Dated\nFT/26-27/0099 5-Dec-2026\nAzure usage for the month of November 2026")
    assert got['invoice_number'] == 'FT/26-27/0099' and got['period'] == '2026-11'
    assert 'invoice_number' not in suggestions("e-Way Bill No. 123456789012")


@pytest.mark.asyncio
async def test_read_again_uses_the_reading_that_adds_up(monkeypatch):
    monkeypatch.setattr(invoices, 'read_text', lambda c, e: "Invoice No: A-1\nSub Total 500.00\nTotal Tax 90.00\nGrand Total 9,999.00")
    ocr = {"documents": [{"fields": {"SubTotal": {"valueCurrency": {"amount": 500, "currencyCode": "INR"}}, "TotalTax": {"valueCurrency": {"amount": 90}}, "InvoiceTotal": {"valueCurrency": {"amount": 590}}}}]}
    asked = []

    async def analyze(content, creds, model='prebuilt-invoice'):
        asked.append(1)
        return ocr
    monkeypatch.setattr(invoices, 'analyze_document', analyze)
    first, _ = await invoices.extract_invoice(b'x', '.pdf', ('e', 'k'))
    assert first['adds_up'] is False and not asked            # upload: quick reading, flagged
    again, _ = await invoices.extract_invoice(b'x', '.pdf', ('e', 'k'), thorough=True)
    assert asked and again['adds_up'] is True
    assert again['suggestions']['total_amount'] == '590' and again['suggestions']['invoice_number'] == 'A-1'


@pytest.mark.asyncio
async def test_read_again_falls_back_to_the_text_when_ocr_fails(monkeypatch):
    monkeypatch.setattr(invoices, 'read_text', lambda c, e: "Sub Total 500.00\nTotal Tax 90.00\nGrand Total 590.00")

    async def analyze(*a, **k):
        return None
    monkeypatch.setattr(invoices, 'analyze_document', analyze)
    got, message = await invoices.extract_invoice(b'x', '.pdf', ('e', 'k'), thorough=True)
    assert got['suggestions']['net_amount'] == '500.00' and 'OCR did not complete' in message
