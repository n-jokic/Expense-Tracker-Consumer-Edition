import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import {
  createOperationKeys, withOperationKey,
  type ActivityExpenses, type ApiClient, type CategorySuggestion, type ExpenseCreateInput,
  type ReceiptAnalyzeResponse, type ReceiptField,
} from '../api/client';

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

export function LiveActivityPage({ client, live, csrfToken }: {
  client: ApiClient;
  live: boolean;
  csrfToken: string | null;
}) {
  const [activity, setActivity] = useState<ActivityExpenses | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [description, setDescription] = useState('');
  const [amount, setAmount] = useState('');
  const [category, setCategory] = useState('Other');
  const [subcategory, setSubcategory] = useState('');
  const [undoToken, setUndoToken] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDescription, setEditDescription] = useState('');
  const [editAmount, setEditAmount] = useState('');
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
      setError(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load Activity');
    }
  }

  useEffect(() => {
    if (live) void refresh();
  }, [client, live]);

  if (!live) return <EmptyState message="Activity is ready for the native session." />;
  if (error && !activity) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!activity) return <main className="page" id="main-content"><LoadingState message="Loading activity…" /></main>;

  const keptReceiptItems = lineItems.filter((item) => item.keep);
  const keptReceiptSum = round2(keptReceiptItems.reduce((sum, item) => sum + (Number(item.amount) || 0), 0));
  const receiptMismatch = analysis !== null && analysis.total_stated !== null
    && Math.abs(keptReceiptSum - analysis.total_stated) > EUR_TOLERANCE;

  async function addExpense(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !description.trim() || !amount) return;
    setBusy(true);
    setError(null);
    try {
      const input: ExpenseCreateInput = {
        description: description.trim(), amount_eur: Number(amount), category,
      };
      if (subcategory.trim()) input.subcategory = subcategory.trim();
      const result = await withOperationKey(operationKeys, 'create', () =>
        client.createExpense(input, csrfToken, operationKey('create')));
      setUndoToken(result.undo_token);
      await refresh();
      releaseOperationKey('create');
      setDescription('');
      setAmount('');
      setSubcategory('');
      setSuggestion(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not add expense');
    } finally {
      setBusy(false);
    }
  }

  async function suggestCategoryForDescription() {
    if (!description.trim()) return;
    setSuggestBusy(true);
    setError(null);
    try {
      const result = await client.suggestCategory(description.trim());
      setSuggestion(result);
      if (result.confidence === null || result.confidence >= CONFIDENT) {
        setCategory(result.category);
        if (result.subcategory) setSubcategory(result.subcategory);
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

  function beginEdit(expense: ActivityExpenses['expenses'][number]) {
    setEditingId(expense.id);
    setEditDescription(expense.description);
    setEditAmount(String(expense.amount_eur));
  }

  function cancelEdit(id: string) {
    releaseOperationKey(`update:${id}`);
    setEditingId(null);
  }

  async function saveEdit(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !editingId) return;
    setBusy(true);
    setError(null);
    try {
      const result = await withOperationKey(operationKeys, `update:${editingId}`, () =>
        client.updateExpense(editingId, {
          description: editDescription.trim(), amount_eur: Number(editAmount),
        }, csrfToken, operationKey(`update:${editingId}`)));
      setUndoToken(result.undo_token);
      await refresh();
      releaseOperationKey(`update:${editingId}`);
      setEditingId(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not update expense');
    } finally {
      setBusy(false);
    }
  }

  async function deleteExpense(id: string) {
    if (!csrfToken) return;
    setBusy(true);
    setError(null);
    try {
      const scope = `delete:${id}`;
      const result = await withOperationKey(operationKeys, scope, () =>
        client.deleteExpense(id, csrfToken, operationKey(scope)));
      setUndoToken(result.undo_token);
      await refresh();
      releaseOperationKey(scope);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not delete expense');
    } finally {
      setBusy(false);
    }
  }

  async function undoLast() {
    if (!csrfToken || !undoToken) return;
    setBusy(true);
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
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not undo expense');
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>Activity</h1>
      <p className="muted">{activity.period.start} – {activity.period.end_exclusive} · €{activity.total_eur.toFixed(2)} spent</p>
      <form className="state-card activity-form" aria-label="Add expense" onSubmit={addExpense}>
        <h2>Quick add</h2>
        <label htmlFor="expense-description">Description</label>
        <input id="expense-description" value={description} onChange={(event) => setDescription(event.target.value)} maxLength={240} required />
        <label htmlFor="expense-amount">Amount (€)</label>
        <input id="expense-amount" type="number" min="0.01" max="1000000" step="0.01" value={amount} onChange={(event) => setAmount(event.target.value)} required />
        <label htmlFor="expense-category">Category</label>
        <input id="expense-category" value={category} onChange={(event) => setCategory(event.target.value)} maxLength={80} />
        <label htmlFor="expense-subcategory">Subcategory</label>
        <input id="expense-subcategory" value={subcategory} onChange={(event) => setSubcategory(event.target.value)} maxLength={80} />
        <div className="inline-form">
          <button type="submit" disabled={!csrfToken || busy || !description.trim() || !amount}>{busy ? 'Saving…' : 'Add expense'}</button>
          <button type="button" onClick={() => void suggestCategoryForDescription()} disabled={suggestBusy || !description.trim()} aria-label="Suggest category">{suggestBusy ? 'Suggesting…' : 'Suggest'}</button>
        </div>
        {suggestion && (
          <p className="muted" role="status">
            {`Suggested ${suggestion.category}${suggestion.subcategory ? ` / ${suggestion.subcategory}` : ''} via ${suggestion.source}`}
            {suggestion.confidence === null ? '' : ` (${Math.round(suggestion.confidence * 100)}% confidence)`}
            {suggestion.confidence !== null && suggestion.confidence < CONFIDENT ? ' — low confidence, please review.' : ''}
          </p>
        )}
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
      {error && <ErrorState message={error} />}
      {undoToken && <p className="undo-bar"><span>Action saved.</span><button type="button" onClick={() => void undoLast()} disabled={busy}>Undo</button></p>}
      {activity.expenses.length === 0 ? <EmptyState message="No expenses in this period." /> : (
        <div aria-label="Expense list">
          {activity.expenses.map((expense) => editingId === expense.id ? (
            <form className="activity-row activity-edit-form" key={expense.id} onSubmit={saveEdit}>
              <label htmlFor={'edit-description-' + expense.id}>Description</label>
              <input id={'edit-description-' + expense.id} value={editDescription} onChange={(event) => setEditDescription(event.target.value)} required />
              <label htmlFor={'edit-amount-' + expense.id}>Amount (€)</label>
              <input id={'edit-amount-' + expense.id} type="number" min="0.01" step="0.01" value={editAmount} onChange={(event) => setEditAmount(event.target.value)} required />
              <button type="submit" disabled={busy}>Save</button>
              <button type="button" onClick={() => cancelEdit(expense.id)} disabled={busy}>Cancel</button>
            </form>
          ) : (
            <article className="activity-row" key={expense.id}>
              <span>{expense.description || expense.category}<small className="muted">{' · '}{expense.date}</small></span>
              <strong>€{expense.amount_eur.toFixed(2)}</strong>
              <div className="activity-actions">
                <button type="button" onClick={() => beginEdit(expense)} disabled={busy} aria-label={'Edit ' + (expense.description || expense.category)}>Edit</button>
                <button type="button" onClick={() => void deleteExpense(expense.id)} disabled={busy} aria-label={'Delete ' + (expense.description || expense.category)}>Delete</button>
              </div>
            </article>
          ))}
        </div>
      )}
    </main>
  );
}
