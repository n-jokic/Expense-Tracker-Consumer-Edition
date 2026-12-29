import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import {
  BriefcaseBusiness, BusFront, CircleDollarSign, CreditCard, Download, HeartPulse, House,
  PencilLine, Plane, ReceiptText, Search, ShoppingBag, ShoppingBasket, Ticket, Trash2, Utensils,
} from 'lucide-react';
import type {
  ApiClient, Bootstrap, ExpenseHistory as HistoryPage, ExpensePatchInput, HistoryExpense, MutationResponse,
} from '../api/client';
import { EmptyState, ErrorState } from '../components/States';
import { usePlanActions, withCurrent } from './planActions';
import { fromRecord } from './money';

const NO_FILTERS = { search: '', categories: [] as string[], currencies: [] as string[] };
const categoryStyles = new Map([
  ['Housing & Utilities', { icon: House, tone: 'blue' }],
  ['Groceries', { icon: ShoppingBasket, tone: 'teal' }],
  ['Dining Out', { icon: Utensils, tone: 'orange' }],
  ['Transport', { icon: BusFront, tone: 'blue' }],
  ['Travel', { icon: Plane, tone: 'purple' }],
  ['Health', { icon: HeartPulse, tone: 'rose' }],
  ['Entertainment', { icon: Ticket, tone: 'purple' }],
  ['Shopping', { icon: ShoppingBag, tone: 'orange' }],
  ['Subscriptions & Software', { icon: BriefcaseBusiness, tone: 'teal' }],
  ['Fees & Taxes', { icon: CircleDollarSign, tone: 'blue' }],
  ['Loans & Debt', { icon: CreditCard, tone: 'rose' }],
]);

function CategoryIcon({ category }: { category: string }) {
  const { icon: Icon, tone } = categoryStyles.get(category) ?? { icon: ReceiptText, tone: 'neutral' };
  return <span className="expense-icon" data-tone={tone}><Icon size={17} aria-hidden="true" /></span>;
}

function amountText(item: HistoryExpense): string {
  return fromRecord(item.amount_eur, item.amount, item.currency);
}

/** A different name for each row, for its buttons. Rows that are equal in all
 * that is shown get a number. */
function rowNames(items: HistoryExpense[]): string[] {
  const names = items.map((item) =>
    `${item.description || item.category}, ${item.date ?? 'no date'}, ${amountText(item)}`);
  return names.map((name, index) => {
    const before = names.slice(0, index).filter((other) => other === name).length;
    return before ? `${name}, number ${before + 1}` : name;
  });
}

function Pager({ label, page, limit, onOffset, disabled = false }: {
  label: string; page: HistoryPage; limit: number; onOffset: (offset: number) => void; disabled?: boolean;
}) {
  const end = page.offset + page.items.length;
  return (
    <nav className="activity-pager" aria-label={label}>
      <button type="button" disabled={disabled || page.offset === 0}
              onClick={() => onOffset(Math.max(0, page.offset - limit))}>Newer</button>
      <span className="muted">{page.total === 0 ? 'No matching rows' : `${page.offset + 1}–${end} of ${page.total}`}</span>
      <button type="button" disabled={disabled || end >= page.total}
              onClick={() => onOffset(page.offset + limit)}>Older</button>
    </nav>
  );
}

/** All expenses with filters and paging, plus the trash. `version` changes
 * when the page saved something, so that the lists load again. */
export function ExpenseHistory({ client, csrfToken, bootstrap, version, onChanged, onError }: {
  client: ApiClient;
  csrfToken: string | null;
  bootstrap: Bootstrap | null;
  version: number;
  /** Without a token, the last Undo offer stays: nothing was saved. */
  onChanged: (undoToken?: string | null) => Promise<void>;
  /** The error of a failed change, or null when it is out of date. The page shows it. */
  onError: (message: string | null) => void;
}) {
  const [page, setPage] = useState<HistoryPage | null>(null);
  const [trash, setTrash] = useState<HistoryPage | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [searchText, setSearchText] = useState('');
  const [filters, setFilters] = useState(NO_FILTERS);
  const [limit, setLimit] = useState(50);
  const [offset, setOffset] = useState(0);
  const [trashOffset, setTrashOffset] = useState(0);
  const [selected, setSelected] = useState<string[]>([]);
  const [editing, setEditing] = useState<HistoryExpense | null>(null);
  const searchInput = useRef<HTMLInputElement>(null);
  const editingForm = useRef<HTMLFormElement>(null);
  const [form, setForm] = useState({
    date: '', description: '', category: '', subcategory: '', amount: '', currency: '', notes: '',
  });
  const title = useRef<HTMLHeadingElement>(null);
  // After an edit: the row and the rows below it, for the keyboard focus. After a
  // delete: only the rows below it. The list loads again after a save, so the row
  // can go away after it got the focus. `index` is the place of the row on the page.
  const returnTo = useRef<{ ids: string[]; index: number; reloading: HistoryPage | null } | null>(null);
  // Each write reports its undo token to the page, which then changes `version`.
  const { busy, error, message, run } = usePlanActions('activity', async () => undefined);
  const submitted = useRef<HTMLElement | null>(null);

  useEffect(() => {
    let current = true;
    client.expenseHistory({ ...filters, limit, offset }).then((result) => {
      if (!current) return;
      setPage(result);
      // An offset past the end gives the last page: keep that page when the list grows again.
      setOffset(result.offset);
      setSelected([]);
      setLoadError(null);
    }).catch((reason) => {
      if (current) setLoadError(reason instanceof Error ? reason.message : 'Could not load the history');
    });
    return () => { current = false; };
  }, [client, version, filters, limit, offset]);

  useEffect(() => {
    let current = true;
    client.expenseHistory({ deleted: true, limit: 25, offset: trashOffset }).then((result) => {
      if (!current) return;
      setTrash(result);
      setTrashOffset(result.offset);
    }).catch((reason) => {
      if (current) setLoadError(reason instanceof Error ? reason.message : 'Could not load the trash');
    });
    return () => { current = false; };
  }, [client, version, trashOffset]);

  useEffect(() => {
    if (editing) document.getElementById(`edit-description-${editing.id}`)?.focus();
  }, [editing]);

  // A failed save or delete: the button was disabled, and so it lost the focus. It
  // can take the focus again only after the render that enables it. This effect
  // comes before the next one, which moves a focus that is still lost.
  useEffect(() => {
    if (busy) return;
    if (error && document.activeElement === document.body) submitted.current?.focus();
    submitted.current = null;
  }, [busy, error]);

  useEffect(() => {
    if (editing || busy || !returnTo.current) return;
    const { ids, index, reloading } = returnTo.current;
    // Only a lost focus: during a slow save the user can move on.
    if (document.activeElement === document.body) {
      let id = ids.find((candidate) => page?.items.some((item) => item.id === candidate));
      if (!id && page && reloading) {
        // The next row can be on the next page: it comes to this place with the reload.
        if (page === reloading && page.offset + page.items.length < page.total) return;
        if (page !== reloading && page.offset === reloading.offset) id = page.items[index]?.id;
        // An older load can end first. It still has the deleted row: wait for the next one.
        if (id && id === reloading.items[index]?.id) return;
      }
      (id ? document.getElementById(`edit-button-${id}`) : title.current)?.focus();
    }
    if (page !== reloading) returnTo.current = null;
  }, [editing, page, busy]);

  const categories = bootstrap?.taxonomy.categories ?? [];
  const currencies = Object.keys(bootstrap?.rates ?? {}).sort();
  const trashNames = rowNames(trash?.items ?? []);
  const filtered = Boolean(filters.search || filters.categories.length || filters.currencies.length);
  const editingOpen = editing !== null;
  const rowActionsLocked = busy || editingOpen;
  // A new expense can move the edited row to a different page during a refresh.
  const items = editing && !page?.items.some((item) => item.id === editing.id)
    ? [editing, ...(page?.items ?? [])]
    : page?.items ?? [];

  const names = rowNames(items);

  function applyFilters(patch: Partial<typeof NO_FILTERS>) {
    setFilters({ ...filters, ...patch });
    setOffset(0);
  }

  function toggle(list: string[], value: string): string[] {
    return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
  }

  async function change(name: string, scope: string, request: (key: string) => Promise<MutationResponse>) {
    let undoToken: string | null | undefined;
    onError(null);
    const outcome = await run(scope, async (key) => {
      try {
        const result = await request(key);
        undoToken = result.undo_token;
        return result;
      } catch (reason) {
        // The name tells it apart from the error of a failed Undo.
        onError(`${name} failed: ${reason instanceof Error ? reason.message : 'Could not save the change.'}`);
        throw reason;
      }
    });
    // A failed request may still have been saved, so the lists load in any case.
    await onChanged(undoToken);
    return outcome;
  }

  function openEdit(item: HistoryExpense) {
    setEditing(item);
    setForm({
      date: item.date ?? '', description: item.description, category: item.category,
      subcategory: item.subcategory, amount: String(item.amount), currency: item.currency, notes: item.notes,
    });
  }

  function cancelEditOnEscape(event: KeyboardEvent<HTMLFormElement>) {
    if (event.key !== 'Escape' || busy || event.defaultPrevented) return;
    event.preventDefault();
    closeEdit(items, null);
  }

  /** `reloading` is the list on screen if a save will replace it. */
  function closeEdit(rows: HistoryExpense[], reloading: HistoryPage | null) {
    const index = rows.findIndex((item) => item.id === editing?.id);
    returnTo.current = { ids: rows.slice(index).map((item) => item.id), index, reloading };
    // Closed without a save: the error of an earlier try is out of date.
    if (!reloading) onError(null);
    setEditing(null);
  }

  async function saveEdit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!csrfToken || !editing || busy) return;
    // Only changed fields: an unchanged foreign amount keeps its old EUR
    // value, and an unchanged category may no longer be in the list.
    const body: ExpensePatchInput = {};
    if (form.date !== (editing.date ?? '')) body.date = form.date;
    if (form.description.trim() !== editing.description) body.description = form.description.trim();
    if (form.category !== editing.category || form.subcategory !== editing.subcategory) {
      body.category = form.category;
      body.subcategory = form.subcategory;
    }
    if (Number(form.amount) !== editing.amount) body.amount = Number(form.amount);
    if (form.currency !== editing.currency) body.currency = form.currency;
    if (form.notes !== editing.notes) body.notes = form.notes;
    const rows = page?.items ?? [];
    if (Object.keys(body).length === 0) {
      closeEdit(rows, null);
      return;
    }
    submitted.current = event.currentTarget.querySelector('[type="submit"]');
    const outcome = await change('Edit', `update:${editing.id}`, (key) =>
      client.updateExpense(editing.id, body, csrfToken, editing.revision, key));
    if (outcome !== 'failed') closeEdit(rows, page);
  }

  function deleteRow(index: number, button: HTMLElement) {
    const item = items[index];
    submitted.current = button;
    returnTo.current = { ids: items.slice(index + 1).map(({ id }) => id), index, reloading: page };
    void change('Delete', `delete:${item.id}`, (key) =>
      client.deleteExpense(item.id, csrfToken as string, item.revision, key));
  }

  async function downloadAll() {
    setDownloadError(null);
    try {
      await client.downloadExport('expenses');
    } catch (reason) {
      setDownloadError(reason instanceof Error ? reason.message : 'Could not download the expenses.');
    }
  }

  function trashSelected() {
    if (!csrfToken || !page) return;
    const items = page.items.filter((item) => selected.includes(item.id))
      .map(({ id, revision }) => ({ id, revision }));
    void change('Move to trash', 'trash', (key) => client.trashExpenses(items, csrfToken, key));
  }

  return (
    <section className="panel history-panel" aria-label="Expense history">
      <header className="history-head">
        <h2 ref={title} tabIndex={-1}>Expense history</h2>
        <p className="muted">All months · newest first</p>
      </header>
      <form className="inline-form history-search" role="search"
            onSubmit={(event) => { event.preventDefault(); applyFilters({ search: searchText.trim() }); }}>
        <div className="history-search-input">
          <Search size={16} aria-hidden="true" />
          <input ref={searchInput} type="search" aria-label="Search descriptions" placeholder="Search descriptions" maxLength={240}
                 value={searchText} onChange={(event) => setSearchText(event.target.value)} disabled={editingOpen} />
        </div>
        <button type="submit" className="history-secondary" disabled={editingOpen}>Search</button>
      </form>
      <div className="history-filters">
        {([['Categories', 'categories', categories], ['Currencies', 'currencies', currencies]] as const).map(([label, name, options]) => (
          <details key={name}>
            <summary>{label}: {filters[name].length === 0 ? 'all' : filters[name].join(', ')}</summary>
            <div className="chip-row" role="group" aria-label={`Filter ${name}`}>
              {options.map((option) => (
                <label key={option}>
                  <input type="checkbox" checked={filters[name].includes(option)} disabled={editingOpen}
                         onChange={() => applyFilters({ [name]: toggle(filters[name], option) })} /> {option}
                </label>
              ))}
            </div>
          </details>
        ))}
        {filtered && (
          <button type="button" className="history-secondary" disabled={editingOpen}
                  onClick={() => { setSearchText(''); applyFilters(NO_FILTERS); }}>Clear filters</button>
        )}
      </div>
      <div className="history-list-controls">
        {page && page.total > 0 && <Pager label="History pages" page={page} limit={limit} onOffset={setOffset} disabled={editingOpen} />}
        <select aria-label="Rows per page" value={limit} disabled={editingOpen}
                onChange={(event) => { setLimit(Number(event.target.value)); setOffset(0); }}>
          {[25, 50, 100].map((size) => <option key={size} value={size}>{size} rows</option>)}
        </select>
        {page && (page.total > 0 || filtered) && (
          <button type="button" className="history-secondary" aria-label="Download all expenses (Excel)" title="Download all expenses (Excel)" onClick={() => void downloadAll()}>
            <Download size={15} aria-hidden="true" />Export
          </button>
        )}
      </div>
      {loadError && <ErrorState message={loadError} />}
      {message && <p className="state-card" role="status">{message}</p>}
      {downloadError && <ErrorState message={downloadError} />}
      {page && page.total === 0 && (
        <EmptyState message={filtered ? 'No expenses match these filters.' : 'No expenses yet. Add your first one with the form.'} />
      )}
      {items.length > 0 && (
        <>
          {selected.length > 0 && (
            <button type="button" className="history-trash-selected" disabled={!csrfToken || rowActionsLocked} onClick={trashSelected}>
              Move {selected.length} selected to trash
            </button>
          )}
          <div aria-label="Expense list">
            {items.map((item, index) => editing?.id === item.id ? (
              <form ref={editingForm} className="activity-edit-form expense-edit-form" key={item.id} onSubmit={saveEdit} onKeyDown={cancelEditOnEscape}
                    aria-label={`Edit ${names[index]}`}>
                <label htmlFor={`edit-description-${item.id}`}>Description
                  <input id={`edit-description-${item.id}`} value={form.description} maxLength={240} required
                         onChange={(event) => setForm({ ...form, description: event.target.value })} />
                </label>
                <label htmlFor={`edit-date-${item.id}`}>Date
                  <input id={`edit-date-${item.id}`} type="date" value={form.date} required
                         onChange={(event) => setForm({ ...form, date: event.target.value })} />
                </label>
                <label htmlFor={`edit-amount-${item.id}`}>Amount
                  <input id={`edit-amount-${item.id}`} type="number" min="0.01" max="1000000" step="0.01"
                         value={form.amount} required
                         onChange={(event) => setForm({ ...form, amount: event.target.value })} />
                </label>
                <label htmlFor={`edit-currency-${item.id}`}>Currency
                  <select id={`edit-currency-${item.id}`} value={form.currency}
                          onChange={(event) => setForm({ ...form, currency: event.target.value })}>
                    {withCurrent(currencies, form.currency).map((option) => <option key={option}>{option}</option>)}
                  </select>
                </label>
                <label htmlFor={`edit-category-${item.id}`}>Category
                  <select id={`edit-category-${item.id}`} value={form.category}
                          onChange={(event) => setForm({ ...form, category: event.target.value, subcategory: '' })}>
                    {withCurrent(categories, form.category).map((option) => <option key={option}>{option}</option>)}
                  </select>
                </label>
                <label htmlFor={`edit-subcategory-${item.id}`}>Subcategory
                  <select id={`edit-subcategory-${item.id}`} value={form.subcategory}
                          onChange={(event) => setForm({ ...form, subcategory: event.target.value })}>
                    <option value="">None</option>
                    {withCurrent(bootstrap?.taxonomy.subcategories[form.category] ?? [], form.subcategory)
                      .map((option) => <option key={option}>{option}</option>)}
                  </select>
                </label>
                <label htmlFor={`edit-notes-${item.id}`}>Notes
                  <input id={`edit-notes-${item.id}`} value={form.notes} maxLength={1000}
                         onChange={(event) => setForm({ ...form, notes: event.target.value })} />
                </label>
                <div className="expense-edit-actions">
                  <button type="submit" disabled={!csrfToken || busy}>Save</button>
                  <button type="button" onClick={() => closeEdit(items, null)} disabled={busy}>Cancel</button>
                </div>
              </form>
            ) : (
              <article className="activity-row expense-row" key={item.id}>
                <input type="checkbox" aria-label={`Select ${names[index]}`}
                       checked={selected.includes(item.id)} disabled={rowActionsLocked}
                       onChange={() => setSelected(toggle(selected, item.id))} />
                <CategoryIcon category={item.category} />
                <div className="activity-text expense-description">
                  <span>{item.description || item.category || 'Untitled expense'}</span>
                  <small className="muted">
                    {item.date ? <time dateTime={item.date}>{item.date}</time> : 'No date'}
                    {item.category && ` · ${item.category}`}{item.subcategory && ` / ${item.subcategory}`}
                    {item.notes && ` · ${item.notes}`}
                  </small>
                </div>
                <strong>{amountText(item)}</strong>
                <div className="activity-actions">
                  <button id={`edit-button-${item.id}`} type="button" className="icon-button" onClick={() => openEdit(item)} disabled={rowActionsLocked}
                          aria-label={`Edit ${names[index]}`} title="Edit expense">
                    <PencilLine size={15} aria-hidden="true" />
                  </button>
                  <button type="button" className="icon-button" disabled={!csrfToken || rowActionsLocked}
                          aria-label={`Delete ${names[index]}`} title="Move to trash"
                          onClick={(event) => deleteRow(index, event.currentTarget)}>
                    <Trash2 size={15} aria-hidden="true" />
                  </button>
                </div>
              </article>
            ))}
          </div>
        </>
      )}
      {trash && trash.total > 0 && (
        <details className="history-deleted">
          <summary>Recently deleted ({trash.total})</summary>
          <div aria-label="Deleted expenses">
            {trash.items.map((item, index) => (
              <article className="activity-row" key={item.id}>
                <span className="activity-text">{item.description || item.category}
                  <small className="muted">{` · ${item.date ?? 'no date'} · ${item.category}`}</small>
                </span>
                <strong>{amountText(item)}</strong>
                <button type="button" disabled={!csrfToken || busy}
                        aria-label={`Restore ${trashNames[index]}`}
                        onClick={() => void change('Restore', `restore:${item.id}`, (key) =>
                          client.restoreExpense(item.id, csrfToken as string, item.revision, key))}>Restore</button>
              </article>
            ))}
          </div>
          {trash.total > 25 && <Pager label="Trash pages" page={trash} limit={25} onOffset={setTrashOffset} />}
        </details>
      )}
    </section>
  );
}
