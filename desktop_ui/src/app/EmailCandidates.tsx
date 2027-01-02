import { useState } from 'react';
import type { ApiClient, EmailCandidate } from '../api/client';
import { ErrorState } from '../components/States';
import { todayIso, usePlanActions, withCurrent } from './planActions';

// An unclear amount is null until the user picks one of its two readings.
type Item = Omit<EmailCandidate, 'amount'> & {
  key: string; amount: number | null; amounts: number[]; currency: string; duplicate: boolean;
};

/** Order emails, pasted or from the inbox. Nothing is saved until the user
 * books an item. A fetched email stays unread until all its items are done. */
export function EmailCandidates({ client, csrfToken, currencies, onBooked }: {
  client: ApiClient;
  csrfToken: string | null;
  currencies: string[];
  onBooked: (undoToken: string | null) => Promise<void>;
}) {
  const [text, setText] = useState('');
  const [items, setItems] = useState<Item[]>([]);
  const [reading, setReading] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [readError, setReadError] = useState<string | null>(null);
  const { busy, error, run } = usePlanActions('email', async () => undefined);

  function addItems(candidates: EmailCandidate[]) {
    setItems((current) => {
      // Fetching again returns the emails that are still open here.
      const open = new Set(current.map((item) => item.uid));
      return [...current, ...candidates.filter((item) => item.uid === null || !open.has(item.uid))
        .map((item) => ({
          ...item, key: crypto.randomUUID(), currency: item.currency ?? '', duplicate: false,
          amount: item.other_amount === null ? item.amount : null,
          amounts: item.other_amount === null ? [] : [item.amount, item.other_amount],
        }))];
    });
  }

  async function markSeen(uids: string[]) {
    if (!csrfToken || uids.length === 0) return;
    try {
      await client.markEmailsSeen(uids, csrfToken);
    } catch {
      setNote('The inbox could not mark an email as read, so the next fetch shows it again.');
    }
  }

  async function read(source: 'text' | 'inbox') {
    if (!csrfToken) return;
    setReading(true);
    setReadError(null);
    setNote(null);
    try {
      if (source === 'text') {
        const { candidates } = await client.parseEmail(text, csrfToken);
        addItems(candidates);
        if (candidates.length === 0) setNote('No amounts found in that text.');
        else setText('');
      } else {
        const result = await client.fetchEmails(csrfToken);
        addItems(result.candidates);
        if (result.checked === 0) setNote('No unread emails found.');
        else if (result.candidates.length === 0) setNote(`Checked ${result.checked} email(s), no order amounts found.`);
        await markSeen(result.uids_without_candidates);
      }
    } catch (reason) {
      setReadError(reason instanceof Error ? reason.message : 'Could not read the email.');
    } finally {
      setReading(false);
    }
  }

  async function finish(item: Item) {
    setItems((current) => current.filter((other) => other.key !== item.key));
    const last = !items.some((other) => other.uid === item.uid && other.key !== item.key);
    if (item.uid !== null && last) await markSeen([item.uid]);
  }

  async function book(item: Item) {
    const { amount } = item;
    if (!csrfToken || amount === null) return;
    let undoToken: string | null = null;
    let duplicate = false;
    const outcome = await run(`book:${item.key}`, async (key) => {
      try {
        const result = await client.createExpense({
          description: item.description, amount, currency: item.currency,
          category: item.category, subcategory: item.subcategory, date: item.date ?? todayIso(),
          reject_duplicate: !item.duplicate,
        }, csrfToken, key);
        undoToken = result.undo_token;
        return result;
      } catch (reason) {
        duplicate = (reason as { code?: string }).code === 'DUPLICATE_EXPENSE';
        throw reason;
      }
    });
    if (duplicate) {
      setItems((current) => current.map((other) => (other.key === item.key ? { ...other, duplicate: true } : other)));
    }
    if (outcome !== 'saved') return;
    await Promise.all([finish(item), onBooked(undoToken)]);
  }

  return (
    <details className="state-card receipt-panel">
      <summary>Order emails</summary>
      <div className="activity-form">
        <p className="muted">Paste an order or shipping email, or fetch unread emails from the inbox in Settings. Nothing is saved until you book an item.</p>
        <label htmlFor="email-text">Email text</label>
        <textarea id="email-text" rows={5} maxLength={100000} value={text} onChange={(event) => setText(event.target.value)} />
        <div className="inline-form">
          <button type="button" disabled={!csrfToken || reading || !text.trim()} onClick={() => void read('text')}>Find items</button>
          <button type="button" disabled={!csrfToken || reading} onClick={() => void read('inbox')}>{reading ? 'Reading…' : 'Fetch unread emails'}</button>
        </div>
      </div>
      {(readError ?? error) && <ErrorState message={(readError ?? error) as string} />}
      {note && <p className="muted" role="status">{note}</p>}
      {items.length > 0 && (
        <div aria-label="Email items">
          {items.map((item) => (
            <article className="activity-row" key={item.key}>
              <span className="activity-text">{item.description}
                <small className="muted">
                  {` · ${item.date ?? 'today'} · ${item.category}`}
                  {item.subcategory && ` / ${item.subcategory}`}
                  {` · ${Math.round(item.confidence * 100)}% sure`}
                  {item.source_email && ` · from "${item.source_email}"`}
                </small>
              </span>
              {item.amounts.length === 0 ? <strong>{item.amount?.toFixed(2)}</strong> : (
                <select aria-label={`Amount of ${item.description}`} value={item.amount ?? ''} disabled={busy}
                        onChange={(event) => setItems(items.map((other) => (
                          other.key === item.key ? { ...other, amount: Number(event.target.value), duplicate: false } : other)))}>
                  {item.amount === null && <option value="">Choose amount</option>}
                  {item.amounts.map((option) => <option key={option} value={option}>{option.toFixed(2)}</option>)}
                </select>
              )}
              <select aria-label={`Currency of ${item.description}`} value={item.currency} disabled={busy}
                      onChange={(event) => setItems(items.map((other) => (
                        other.key === item.key ? { ...other, currency: event.target.value, duplicate: false } : other)))}>
                {!item.currency && <option value="">Choose currency</option>}
                {withCurrent(currencies, item.currency).map((option) => <option key={option}>{option}</option>)}
              </select>
              <div className="activity-actions">
                <button type="button" disabled={!csrfToken || busy || !item.currency || item.amount === null} aria-label={`Book ${item.description}`}
                        onClick={() => void book(item)}>{item.duplicate ? 'Book anyway' : 'Book'}</button>
                <button type="button" disabled={busy} aria-label={`Discard ${item.description}`}
                        onClick={() => void finish(item)}>Discard</button>
              </div>
            </article>
          ))}
        </div>
      )}
    </details>
  );
}
