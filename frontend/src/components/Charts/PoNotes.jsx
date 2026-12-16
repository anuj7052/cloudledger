import { useState } from 'react';
import { Link } from 'react-router-dom';
import { BookOpen, CalendarClock, ChevronDown, FileCheck2, StickyNote } from 'lucide-react';
import { isPoNote, noteColor, shiftDay, todayIso } from '../../utils/costNotes';

const OPEN_KEY = 'cost-notes-panel-open';
const readOpen = () => { try { return localStorage.getItem(OPEN_KEY) === '1'; } catch { return false; } };

/*
 * Notes on why cost moved, closed until someone opens it. Only the last two
 * days are listed here; every note stays in the Day book.
 */
export default function PoNotes({ notes: all = [], names = {} }) {
  const [open, setOpen] = useState(readOpen);
  if (!all.length) return null;
  const today = todayIso();
  const since = shiftDay(today, -1);
  const notes = all.filter(n => n.note_date >= since && n.note_date <= today);
  const toggle = () => setOpen(v => { try { localStorage.setItem(OPEN_KEY, v ? '0' : '1'); } catch { /* private window */ } return !v; });
  const day = d => new Date(`${d}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
  const todays = notes.filter(n => n.note_date === today);
  const rest = notes.filter(n => n.note_date !== today).sort((a, b) => b.note_date.localeCompare(a.note_date));
  const po = notes.filter(isPoNote).length;
  const Item = ({ n }) => {
    const tone = isPoNote(n) ? noteColor('orange') : noteColor(n.color);
    return (
      <li className="flex flex-wrap items-start gap-3 rounded-xl px-4 py-3 shadow-sm" style={{ background: tone.bg, color: tone.text, borderLeft: `4px solid ${tone.dot}` }}>
        <span className="w-24 shrink-0 text-xs font-semibold">{n.note_date === today ? 'Today' : day(n.note_date)}</span>
        <div className="min-w-0 flex-1">
          {isPoNote(n) && <span className="mb-1 mr-2 inline-block rounded-full bg-[#ea580c] px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-[#ffffff]">PO / BOQ</span>}
          <p className="inline whitespace-pre-wrap text-sm">{n.body}</p>
          {n.linked_service && <p className="mt-1 text-xs font-semibold">↳ {n.linked_service.name}{n.linked_service.po_number ? ` · PO ${n.linked_service.po_number}` : ''}{n.linked_service.boq_ref ? ` · BOQ ${n.linked_service.boq_ref}` : ''}</p>}
          <p className="mt-0.5 text-[11px] opacity-70">{n.author_name} · {n.subscription_id ? names[n.subscription_id] || 'Unnamed subscription' : 'Whole tenant'}</p>
        </div>
      </li>
    );
  };
  return (
    <section className="rounded-2xl border-2 border-[#fdba74] bg-[#fff7ed] p-4" aria-labelledby="period-notes-title">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <button type="button" onClick={toggle} aria-expanded={open} aria-controls="period-notes-body"
          className="flex items-center gap-2 rounded-lg text-left text-base font-semibold text-[#9a3412] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ea580c]">
          <ChevronDown className={`h-5 w-5 transition-transform ${open ? '' : '-rotate-90'}`} />
          <StickyNote className="h-5 w-5" /><span id="period-notes-title">Notes — why cost changed</span>
          <span className="rounded-full bg-[#ea580c] px-2 py-0.5 text-xs font-semibold text-[#ffffff]">{notes.length}</span>
        </button>
        <div className="flex items-center gap-3 text-xs text-[#9a3412]/80">
          <span>{notes.length ? `${notes.length} in the last 2 days${po ? ` · ${po} from PO / BOQ` : ''}` : 'No notes in the last 2 days'}</span>
          <Link to="/day-book" className="inline-flex items-center gap-1 font-semibold text-[#c2410c] hover:underline"><BookOpen className="h-3.5 w-3.5" />Day book — all notes</Link>
        </div>
      </div>
      {open && <div id="period-notes-body">
      {!notes.length && <p className="mt-3 text-sm text-[#9a3412]/80">Nothing noted today or yesterday. Older notes are in the Day book.</p>}
      {todays.length > 0 && (
        <div className="mt-4">
          <h3 className="mb-2 flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-[#c2410c]"><CalendarClock className="h-4 w-4" />Today ({todays.length})</h3>
          <ol className="space-y-2">{todays.map(n => <Item key={n.id} n={n} />)}</ol>
        </div>
      )}
      {rest.length > 0 && (
        <div className="mt-4">
          <h3 className="mb-2 flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-[#c2410c]"><FileCheck2 className="h-4 w-4" />Yesterday ({rest.length})</h3>
          <ol className="space-y-2">{rest.map(n => <Item key={n.id} n={n} />)}</ol>
        </div>
      )}
      </div>}
    </section>
  );
}
