import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { CalendarDays, Check, Plus, Sparkles } from 'lucide-react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import { EmailCandidates } from './EmailCandidates';
import { ExpenseHistory } from './ExpenseHistory';
import { todayIso, withCurrent } from './planActions';
import {
  createOperationKeys, withOperationKey,
  type ActivityExpenses, type ApiClient, type Bootstrap, type CategorySuggestion, type ExpenseCreateInput,
  type ReceiptAnalyzeResponse, type ReceiptField,
} from '../api/client';
import { fromEur } from './money';
import './activity.css';
import { coveredDates } from './period';

type ReceiptRowState = { description: string; amount: string; keep: boolean };

// Mirrors the backend LOW_CONF gate (ingestion/receipt/confidence.py).
const CONFIDENT = 0.55;
const EUR_TOLERANCE = 0.01;

function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

function status409Hint(reason: unknown): string | null {
  return (reason as { status?: number }).status === 409
    ? 'The operation may have already succeeded — check the expense list before retrying.'
    : null;
}

function fieldLabel(label: string, field: ReceiptField): string {
  const value = field.missing || field.value === null || field.value === '' ? 'missing' : String(field.value);
  return `${label}: ${value} · ${Math.round(field.confidence * 100)}%`;
}

export function LiveActivityPage({ client, live, csrfToken, focusEntry = false }: {
  client: ApiClient;
  live: boolean;
  csrfToken: string | null;
  /** The user came here to add an expense. */
  focusEntry?: boolean;
}) {
  const descriptionInput = useRef<HTMLInputElement>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const addResult = useRef<'saved' | 'failed' | null>(null);
  const [activity, setActivity] = useState<ActivityExpenses | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [description, setDescription] = useState('');
  const [amount, setAmount] = useState('');
  const [category, setCategory] = useState('Other');
  const [subcategory, setSubcategory] = useState('');
  const [currency, setCurrency] = useState('EUR');
  const [date, setDate] = useState(todayIso());
  const [notes, setNotes] = useState('');
  const [recurring, setRecurring] = useState(false);
  const [showExtras, setShowExtras] = useState(false);
  const [duplicate, setDuplicate] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [bootstrap, setBootstrap] = useState<Bootstrap | null>(null);
  const [version, setVersion] = useState(0);
  const [undoToken, setUndoToken] = useState<string | null>(null);
  // Undo and page errors are shown where the last action was made.
  const [feedbackPlace, setFeedbackPlace] = useState<'form' | 'list'>('form');
  // The last change in the history failed. An older Undo can be on screen with it.
  const [listError, setListError] = useState<string | null>(null);
  const [suggestion, setSuggestion] = useState<CategorySuggestion | null>(null);
  const [suggestBusy, setSuggestBusy] = useState(false);
  const [receiptFile, setReceiptFile] = useState<File | null>(null);
  const [analysis, setAnalysis] = useState<ReceiptAnalyzeResponse | null>(null);
  const [lineItems, setLineItems] = useState<ReceiptRowState[]>([]);
  const [overrideMismatch, setOverrideMismatch] = useState(false);
  const [receiptError, setReceiptError] = useState<string | null>(null);
  const [receiptSaved, setReceiptSaved] = useState<string | null>(null);
  const [receiptBusy, setReceiptBusy] = useState(false);
  const operationKeys = useMemo(() => createOperationKeys('activity'), []);

  function operationKey(scope: string) {
    return operationKeys.key(scope);
  }

  function releaseOperationKey(scope: string) {
    operationKeys.release(scope);
  }

  async function refresh() {
    try {
      setActivity(await client.activityExpenses());
      setVersion((current) => current + 1);
      setError(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load Activity');
    }
  }

  useEffect(() => {
    if (!live) return;
    void refresh();
    client.bootstrap().then(setBootstrap).catch((reason) => {
      setError(reason instanceof Error ? reason.message : 'Could not load the categories and currencies');
    });
  }, [client, live]);

  const loaded = activity !== null;
  useEffect(() => {
    // Not if the user has moved on during the load.
    if (loaded && focusEntry && document.activeElement === document.body) descriptionInput.current?.focus();
  }, [loaded, focusEntry]);

  // The button was disabled during the save, and so it lost the focus. Not if the
  // user has moved on, or saved with Enter in a field.
  useEffect(() => {
    if (busy || !addResult.current) return;
    if (document.activeElement === document.body) {
      (addResult.current === 'saved' ? descriptionInput : addButton).current?.focus();
    }
    addResult.current = null;
  }, [busy]);

  if (!live) return <EmptyState message="Activity is ready for the native session." />;
  if (error && !activity) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!activity) return <main className="page" id="main-content"><LoadingState message="Loading activity…" /></main>;

  const keptReceiptItems = lineItems.filter((item) => item.keep);
  const keptReceiptSum = round2(keptReceiptItems.reduce((sum, item) => sum + (Number(item.amount) || 0), 0));
  const receiptMismatch = analysis !== null && analysis.total_stated !== null
    && Math.abs(keptReceiptSum - analysis.total_stated) > EUR_TOLERANCE;

  const categories = bootstrap?.taxonomy.categories ?? [];
  const subcategories = bootstrap?.taxonomy.subcategories[category] ?? [];
  const currencies = Object.keys(bootstrap?.rates ?? {}).sort();
  const extrasInUse = [subcategory, notes.trim(), recurring].filter(Boolean).length;

  async function addExpense(rejectDuplicate: boolean) {
    if (!csrfToken || !description.trim() || !amount) return;
    setBusy(true);
    setFeedbackPlace('form');
    setListError(null);
    setError(null);
    setDuplicate(null);
    setSaved(null);
    addResult.current = 'failed';
    try {
      const input: ExpenseCreateInput = {
        description: description.trim(), amount: Number(amount), currency, category, subcategory,
        date, notes: notes.trim(), recurring, reject_duplicate: rejectDuplicate,
      };
      if (suggestion) {
        input.suggestion = {
          source: suggestion.source, category: suggestion.category, confidence: suggestion.confidence,
        };
      }
      const result = await withOperationKey(operationKeys, 'create', () =>
        client.createExpense(input, csrfToken, operationKey('create')));
      setUndoToken(result.undo_token);
      setSaved(result.message);
      addResult.current = 'saved';
      releaseOperationKey('create');
      // The fields stay open during the save: text of the next entry must stay.
      setDescription((current) => (current === description ? '' : current));
      setAmount((current) => (current === amount ? '' : current));
      setNotes((current) => (current === notes ? '' : current));
      setSubcategory('');
      setRecurring(false);
      setSuggestion(null);
      await refresh();
    } catch (reason) {
      if ((reason as { code?: string }).code === 'DUPLICATE_EXPENSE') {
        setDuplicate((reason as Error).message);
        return;
      }
      setError(reason instanceof Error ? reason.message : 'Could not add expense');
    } finally {
      setBusy(false);
    }
  }

  async function suggestCategoryForDescription() {
    if (!description.trim()) return;
    setSuggestBusy(true);
    setFeedbackPlace('form');
    setError(null);
    try {
      const result = await client.suggestCategory(description.trim());
      setSuggestion(result);
      if (result.confidence === null || result.confidence >= CONFIDENT) {
        setCategory(result.category);
        setSubcategory(result.subcategory);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not suggest a category');
    } finally {
      setSuggestBusy(false);
    }
  }

  function setLineItem(index: number, patch: Partial<ReceiptRowState>) {
    setLineItems((current) => current.map((item, position) => (position === index ? { ...item, ...patch } : item)));
  }

  async function analyzeReceiptImage(event: FormEvent) {
    event.preventDefault();
    if (!receiptFile) return;
    setReceiptBusy(true);
    setReceiptError(null);
    setReceiptSaved(null);
    try {
      const result = await client.analyzeReceipt(receiptFile, csrfToken ?? undefined);
      setAnalysis(result);
      setLineItems(result.line_items.map((item) => ({
        description: item.description, amount: String(item.line_total), keep: true,
      })));
    } catch (reason) {
      setAnalysis(null);
      setLineItems([]);
      const message = reason instanceof Error ? reason.message : 'Could not analyze the receipt image';
      if ((reason as { status?: number }).status === 503) {
        setReceiptError(`OCR unavailable: ${message}`);
      } else {
        setReceiptError(message);
      }
    } finally {
      setReceiptBusy(false);
    }
  }

  async function saveReceipt() {
    if (!csrfToken || !analysis || keptReceiptItems.length === 0) return;
    setReceiptBusy(true);
    setReceiptError(null);
    const scope = 'receipt-save';
    const fields = analysis.fields;
    const currency = typeof fields.currency.value === 'string' && fields.currency.value
      ? fields.currency.value : undefined;
    const date = typeof fields.date.value === 'string' && fields.date.value ? fields.date.value : undefined;
    const batchCategory = typeof fields.category.value === 'string' && fields.category.value
      ? fields.category.value : 'Other';
    const batchSubcategory = typeof fields.subcategory.value === 'string' ? fields.subcategory.value : '';
    try {
      const result = await withOperationKey(operationKeys, scope, () => client.saveReceiptItems({
        items: keptReceiptItems.map((item) => ({
          description: item.description.trim(), amount: Number(item.amount),
          currency, date, category: batchCategory, subcategory: batchSubcategory, notes: '',
        })),
        source_total: analysis.total_stated,
        override_total_mismatch: overrideMismatch,
      }, csrfToken, operationKey(scope)));
      setReceiptSaved(result.message || `Saved ${keptReceiptItems.length} item(s) from this receipt.`);
      setAnalysis(null);
      setLineItems([]);
      setReceiptFile(null);
      setOverrideMismatch(false);
      await refresh();
      releaseOperationKey(scope);
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : 'Could not save the receipt items';
      setReceiptError(status409Hint(reason) ? `${message} ${status409Hint(reason)}` : message);
    } finally {
      setReceiptBusy(false);
    }
  }

  async function undoLast() {
    if (!csrfToken || !undoToken) return;
    setBusy(true);
    setListError(null);
    setError(null);
    const token = undoToken;
    const scope = `undo:${token}`;
    try {
      const result = await withOperationKey(operationKeys, scope, () =>
        client.undoExpense(token, csrfToken, operationKey(scope)));
      if (!result.changed) {
        setError(result.message || 'Undo was not applied. Refresh and try again.');
        return;
      }
      await refresh();
      releaseOperationKey(scope);
      setUndoToken(null);
      setSaved(feedbackPlace === 'form' ? result.message : null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not undo expense');
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="page activity-page" id="main-content">
      <header className="page-head">
        <h1>Activity</h1>
        <p className="activity-month">
          <CalendarDays size={16} aria-hidden="true" />
          <span>{coveredDates(activity.period)}</span>
          <strong>{fromEur(activity.total_eur)} spent</strong>
        </p>
      </header>
      <div className="split activity-split">
      <div className="split-side">
      <form className="state-card activity-form entry-form" aria-label="Add expense" onChange={() => setDuplicate(null)} onSubmit={(event) => { event.preventDefault(); void addExpense(true); }}>
        <h2><span className="entry-icon"><Plus size={16} aria-hidden="true" /></span>Add expense</h2>
        <div className="entry-fields">
          <div className="entry-description">
            <label htmlFor="expense-description">Description</label>
            <input id="expense-description" ref={descriptionInput} value={description} onChange={(event) => { setDescription(event.target.value); setSuggestion(null); }} maxLength={240} required />
          </div>
          <div className="entry-half entry-amount">
            <label htmlFor="expense-amount">Amount ({currency})</label>
            <input id="expense-amount" type="number" min="0.01" max="1000000" step="0.01" value={amount} onChange={(event) => setAmount(event.target.value)} required />
          </div>
          <div className="entry-half entry-currency">
            <label htmlFor="expense-currency">Currency</label>
            <select id="expense-currency" value={currency} onChange={(event) => setCurrency(event.target.value)}>
              {withCurrent(currencies, currency).map((option) => <option key={option}>{option}</option>)}
            </select>
          </div>
          <div className="entry-category">
            <label htmlFor="expense-category">Category</label>
            <select id="expense-category" value={category} onChange={(event) => { setCategory(event.target.value); setSubcategory(''); }}>
              {withCurrent(categories, category).map((option) => <option key={option}>{option}</option>)}
            </select>
          </div>
          <div className="entry-half entry-date">
            <label htmlFor="expense-date">Date</label>
            <input id="expense-date" type="date" value={date} onChange={(event) => setDate(event.target.value)} required />
          </div>
        </div>
        {/* Only the compact layout shows this button; the wide form shows all fields. */}
        <button type="button" className="entry-more" aria-expanded={showExtras} aria-controls="expense-extras" onClick={() => setShowExtras(!showExtras)}>
          {showExtras ? 'Fewer details' : `More details${extrasInUse ? ` (${extrasInUse} set)` : ''}`}
        </button>
        <div id="expense-extras" className={showExtras ? 'entry-extras' : 'entry-extras entry-extras-closed'}>
          <div className="entry-half">
            <label htmlFor="expense-subcategory">Subcategory</label>
            <select id="expense-subcategory" value={subcategory} onChange={(event) => setSubcategory(event.target.value)}>
              <option value="">None</option>
              {withCurrent(subcategories, subcategory).map((option) => <option key={option}>{option}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="expense-notes">Notes (optional)</label>
            <input id="expense-notes" value={notes} onChange={(event) => setNotes(event.target.value)} maxLength={1000} />
          </div>
          <label>
            <input type="checkbox" checked={recurring} onChange={(event) => setRecurring(event.target.checked)} />
            {' '}Also save as recurring template
          </label>
        </div>
        <div className="inline-form entry-actions">
          <button ref={addButton} type="submit" disabled={!csrfToken || busy || !description.trim() || !amount}>{busy ? 'Saving…' : 'Add expense'}</button>
          <button type="button" onClick={() => void suggestCategoryForDescription()} disabled={suggestBusy || !description.trim()} aria-label="Suggest category">
            <Sparkles size={14} aria-hidden="true" />{suggestBusy ? 'Suggesting…' : 'Suggest'}
          </button>
        </div>
        <div className="entry-result">
          <p role="status" aria-label="Save result">{saved}</p>
          {feedbackPlace === 'form' && undoToken && (
            <button type="button" onClick={() => void undoLast()} disabled={busy}>{saved ? 'Undo' : 'Undo previous change'}</button>
          )}
        </div>
        {suggestion && (
          <p className="muted" role="status">
            {`Suggested ${suggestion.category}${suggestion.subcategory ? ` / ${suggestion.subcategory}` : ''} via ${suggestion.source}`}
            {suggestion.confidence === null ? '' : ` (${Math.round(suggestion.confidence * 100)}% confidence)`}
            {suggestion.confidence !== null && suggestion.confidence < CONFIDENT ? ' — low confidence, please review.' : ''}
          </p>
        )}
        {duplicate && (
          <div role="alert">
            <p className="form-error">{duplicate}</p>
            <button type="button" onClick={() => void addExpense(false)} disabled={busy}>Add it anyway</button>
          </div>
        )}
        {feedbackPlace === 'form' && error && <ErrorState message={error} />}
      </form>
      <details className="state-card receipt-panel">
        <summary>Scan receipt</summary>
        <form className="activity-form" aria-label="Scan receipt" onSubmit={analyzeReceiptImage}>
          <label htmlFor="receipt-image">Receipt image (PNG or JPEG)</label>
          <input id="receipt-image" type="file" accept="image/png,image/jpeg,image/jpg" onChange={(event) => {
            setReceiptFile(event.target.files?.[0] ?? null);
            setAnalysis(null);
            setLineItems([]);
            setReceiptError(null);
            setReceiptSaved(null);
            setOverrideMismatch(false);
          }} />
          <button type="submit" disabled={!receiptFile || receiptBusy}>{receiptBusy ? 'Analyzing…' : 'Analyze receipt'}</button>
        </form>
        {receiptError && <ErrorState message={receiptError} />}
        {receiptSaved && <p className="state-card" role="status">{receiptSaved}</p>}
        {analysis && (
          <section aria-label="Receipt draft">
            <h2>Check the scanned draft</h2>
            {analysis.warnings.length > 0 && (
              <ul className="import-issues" aria-label="Scan warnings">
                {analysis.warnings.map((warning, index) => <li key={`${index}-${warning}`}>{warning}</li>)}
              </ul>
            )}
            <div className="chip-row" aria-label="Draft fields">
              <span className="chip">{fieldLabel('Total', analysis.fields.amount)}</span>
              <span className="chip">{fieldLabel('Merchant', analysis.fields.description)}</span>
              <span className="chip">{fieldLabel('Date', analysis.fields.date)}</span>
              <span className="chip">{fieldLabel('Currency', analysis.fields.currency)}</span>
              <span className="chip">{fieldLabel('Category', analysis.fields.category)}</span>
              <span className="chip">{fieldLabel('Subcategory', analysis.fields.subcategory)}</span>
            </div>
            {lineItems.length === 0 ? (
              <EmptyState message="No item rows were found on this receipt." />
            ) : (
              <div className="receipt-items" aria-label="Receipt line items">
                {lineItems.map((item, index) => (
                  <div className="receipt-item" key={index}>
                    <input
                      type="checkbox" aria-label={`Keep item ${index + 1}`}
                      checked={item.keep}
                      onChange={(event) => setLineItem(index, { keep: event.target.checked })}
                    />
                    <span className="receipt-item-label">{`Row ${index + 1}`}</span>
                    <input
                      aria-label={`Item description row ${index + 1}`} value={item.description} maxLength={240}
                      onChange={(event) => setLineItem(index, { description: event.target.value })}
                    />
                    <input
                      aria-label={`Item amount row ${index + 1}`} type="number" min="0" step="0.01" value={item.amount}
                      onChange={(event) => setLineItem(index, { amount: event.target.value })}
                    />
                  </div>
                ))}
              </div>
            )}
            <p className="muted">
              {`Kept items total: ${keptReceiptSum.toFixed(2)}`}
              {analysis.total_stated !== null ? ` · Receipt total: ${analysis.total_stated.toFixed(2)}` : ''}
            </p>
            {receiptMismatch && analysis.total_stated !== null && (
              <p
                className="form-error" role="alert"
                aria-label={`The kept items sum to ${keptReceiptSum.toFixed(2)} but the receipt says ${analysis.total_stated.toFixed(2)}.`}
              >
                {`The kept items sum to ${keptReceiptSum.toFixed(2)} but the receipt says ${analysis.total_stated.toFixed(2)}. Edit the rows or tick "Import anyway".`}
              </p>
            )}
            <label htmlFor="receipt-override-mismatch">
              <input
                id="receipt-override-mismatch" type="checkbox" checked={overrideMismatch}
                onChange={(event) => setOverrideMismatch(event.target.checked)}
              />
              {' '}Import anyway even if the totals do not match
            </label>
            <button type="button" onClick={() => void saveReceipt()} disabled={!csrfToken || receiptBusy || keptReceiptItems.length === 0 || keptReceiptItems.some((item) => !(Number(item.amount) > 0))}>
              {receiptBusy ? 'Saving…' : 'Save receipt items'}
            </button>
          </section>
        )}
      </details>
      <EmailCandidates client={client} csrfToken={csrfToken} currencies={currencies} onBooked={async (token) => {
        setSaved(null);
        setListError(null);
        setUndoToken(token);
        setFeedbackPlace('list');
        await refresh();
      }} />
      </div>
      <div className="split-main">
      {(listError || (feedbackPlace === 'list' && (error || undoToken))) && (
        <div className="list-feedback">
          {(listError ?? error) && <ErrorState message={(listError ?? error) as string} />}
          {feedbackPlace === 'list' && undoToken && (
            <div className="undo-bar">
              {!listError && <span><Check size={16} aria-hidden="true" />Action saved.</span>}
              <button type="button" onClick={() => void undoLast()} disabled={busy}>{listError ? 'Undo previous change' : 'Undo'}</button>
            </div>
          )}
        </div>
      )}
      <ExpenseHistory
        client={client} csrfToken={csrfToken} bootstrap={bootstrap} version={version}
        onChanged={async (token) => {
          if (token !== undefined) {
            setSaved(null);
            setUndoToken(token);
            setFeedbackPlace('list');
          }
          await refresh();
        }}
        onError={setListError}
      />
      </div>
      </div>
    </main>
  );
}
