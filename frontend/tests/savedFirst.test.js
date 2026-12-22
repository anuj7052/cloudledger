import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { followUp } from '../src/store/useAppStore';
import { draftFrom, entryPayload, fullAmount } from '../src/utils/billEntry';

const updating = value => Object.defineProperty({ value, coverage: { updating: true } }, '__updating', { value: true });

describe('saved figures first', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('asks again until the newer figures arrive, then stops', async () => {
    const run = vi.fn().mockResolvedValueOnce(updating(1)).mockResolvedValue({ value: 2, coverage: {} });
    const seen = [];
    followUp('k1', run, d => seen.push(d.value));
    followUp('k1', run, d => seen.push(d.value)); // a second panel asking the same does not double it
    await vi.advanceTimersByTimeAsync(120000);
    expect(run).toHaveBeenCalledTimes(2);
    expect(seen).toEqual([1, 2]);
  });

  it('gives up after a few tries and stops saying it is reading', async () => {
    const run = vi.fn().mockImplementation(async () => updating(1));
    let last;
    followUp('k2', run, d => { last = d; });
    await vi.advanceTimersByTimeAsync(600000);
    expect(run).toHaveBeenCalledTimes(7);
    expect(last.coverage.updating).toBe(false);
  });
});

describe('bill to entry', () => {
  const bill = { invoice_number: 'INV-1', net_amount: '0.1', tax_amount: '0.2' };
  it('puts the full amount on the bill’s own column and keeps the rest of the saved entry', () => {
    expect(fullAmount(bill)).toBe('0.3');
    const entry = { id: 'e', revision: 3, customer_amount: '900', received_amount: null, notes: 'old' };
    const draft = draftFrom({ entry, bill, column: 'distributor_amount' });
    expect(draft).toMatchObject({ customer_amount: '900', distributor_amount: '0.3', distributor_invoice: 'INV-1', notes: 'old' });
    expect(draft.invoice_number).toBeUndefined();
    const sent = entryPayload({ ...draft, received_amount: '' }, entry);
    expect(sent).toMatchObject({ received_amount: null, entry_id: 'e', revision: 3 });
  });
});
