import { describe, expect, it } from 'vitest';
import { splitQuoted } from './mailText';

describe('splitQuoted', () => {
  it('separates the new text from the quoted earlier mail', () => {
    expect(splitQuoted('Thanks, fixed now.\n\nOn Mon, 2 Nov 2026 at 10:00, Ravi <ravi@acme.in> wrote:\n> VM is down')).toEqual(['Thanks, fixed now.', 'On Mon, 2 Nov 2026 at 10:00, Ravi <ravi@acme.in> wrote:\n> VM is down']);
  });
  it('handles Outlook headers', () => {
    expect(splitQuoted('Done.\nFrom: Ravi\nSent: Monday\nTo: Support\nold text')[0]).toBe('Done.');
  });
  it('keeps a mail with no quote whole', () => {
    expect(splitQuoted('Just this')).toEqual(['Just this', '']);
  });
});
