/* The monthly entry a bill becomes: which value each column starts with, and what is sent. */

export const BLANK_ENTRY = {
  invoice_number: '', customer_amount: '', distributor_amount: '', usage_amount: '', distributor: '', distributor_invoice: '',
  billing_type: 'Azure usage', received_amount: '', received_on: '', payment_status: '', notes: '',
  amount_basis: 'gross', status: 'recorded', cost_scope: 'subscription',
};
const MONEY = ['customer_amount', 'distributor_amount', 'usage_amount', 'received_amount'];
const INVOICE_COLUMN = { customer_amount: 'invoice_number', distributor_amount: 'distributor_invoice' };

/** Before tax + tax, added in ten-thousandths so 0.1 + 0.2 stays 0.3. */
export function fullAmount(bill) {
  if (bill.net_amount === '' || bill.net_amount == null) return '';
  const units = v => Math.round((Number(v) || 0) * 10000);
  return String((units(bill.net_amount) + units(bill.tax_amount)) / 10000);
}

/** The saved entry's columns, with this bill's amount and invoice number put in their own. */
export function draftFrom({ entry, bill, column, work }) {
  const out = {};
  for (const field of Object.keys(BLANK_ENTRY)) if (entry?.[field] != null) out[field] = entry[field];
  if (!entry) out.distributor = work?.distributor || '';
  out[column] = fullAmount(bill);
  const invoice = INVOICE_COLUMN[column];
  if (invoice && bill.invoice_number) out[invoice] = bill.invoice_number;
  return out;
}

export function entryPayload(value, entry) {
  const out = {};
  for (const field of Object.keys(BLANK_ENTRY)) out[field] = MONEY.includes(field) && value[field] === '' ? null : value[field];
  return { ...out, entry_id: entry?.id || '', revision: entry?.revision || 0 };
}
