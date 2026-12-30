import { useEffect, useState, type FormEvent } from 'react';
import type { ApiClient, Bootstrap, PurchaseInput, PurchaseItem, PurchasesResponse } from '../api/client';
import { CategoryRows, type CategoryLayout } from './CategoryRows';
import { EmptyState, ErrorState } from '../components/States';
import { usePlanActions, withCurrent } from './planActions';
import { fromEur, fromRecord } from './money';

const RATE_LABELS: Record<PurchasesResponse['hourly_rate_source'], string> = {
  income: 'from your hourly income',
  salary: 'from your salary, at 160 hours per month',
  none: '',
};

// A funding choice in the select: '' (no target), 'unallocated', 'new_goal'
// or 'goal:<ref>'.
const EMPTY_FORM = {
  name: '', category: '', price: '', currency: 'EUR', usage: '0', importance: '3',
  notes: '', funding: 'unallocated', newGoal: '', newTarget: '0',
};

function fundingChoice(item: PurchaseItem): string {
  return item.funding_source === 'savings_goal' ? `goal:${item.funding_goal_ref}` : item.funding_source ?? '';
}

/** Expected use against work-hours, split at the median. The position shows
 * the priority, so all points have one color. The table lists the same values. */
function PriorityMatrix({ data, items }: { data: PurchasesResponse; items: PurchaseItem[] }) {
  const [width, height, left, right, top, bottom] = [640, 300, 44, 12, 20, 36];
  const maxUse = Math.max(data.median_usage_hours * 2, ...items.map((item) => item.usage_hours)) * 1.1 || 1;
  const maxWork = Math.max(data.median_work_hours * 2, ...items.map((item) => item.work_hours ?? 0)) * 1.1 || 1;
  const x = (use: number) => left + (use / maxUse) * (width - left - right);
  const y = (work: number) => height - bottom - (work / maxWork) * (height - top - bottom);
  const [midX, midY] = [x(data.median_usage_hours), y(data.median_work_hours)];
  return (
    <figure className="chart-figure">
      <svg viewBox={`0 0 ${width} ${height}`} role="img" focusable="false"
           aria-label={`Priority matrix. ${items.map((item) => `${item.name}: ${item.quadrant}`).join(', ')}`}>
        <line className="chart-axis" x1={left} x2={width - right} y1={y(0)} y2={y(0)} />
        <line className="chart-axis" x1={left} x2={left} y1={top} y2={y(0)} />
        <line className="chart-axis" strokeDasharray="4 4" x1={midX} x2={midX} y1={top} y2={y(0)} />
        <line className="chart-axis" strokeDasharray="4 4" x1={left} x2={width - right} y1={midY} y2={midY} />
        <text className="chart-label" x={left + 4} y={top - 6}>Reconsider</text>
        <text className="chart-label" x={width - right} y={top - 6} textAnchor="end">Plan &amp; save</text>
        <text className="chart-label" x={left + 4} y={y(0) - 5}>Maybe later</text>
        <text className="chart-label" x={width - right} y={y(0) - 5} textAnchor="end">Quick wins</text>
        <text className="chart-label" x={left} y={height - 20} textAnchor="middle">0</text>
        <text className="chart-label" x={midX} y={height - 20} textAnchor="middle">{data.median_usage_hours.toFixed(0)}</text>
        <text className="chart-label" x={(left + width - right) / 2} y={height - 6} textAnchor="middle">Expected use (hours per month)</text>
        <text className="chart-label" x={left - 6} y={midY + 3} textAnchor="end">{data.median_work_hours.toFixed(0)}</text>
        <text className="chart-label" transform={`translate(12 ${(top + y(0)) / 2}) rotate(-90)`} textAnchor="middle">Work-hours needed</text>
        {items.map((item) => {
          const [cx, cy] = [x(item.usage_hours), y(item.work_hours ?? 0)];
          const nearRight = cx > width * 0.75;
          return (
            <g key={item.id}>
              <title>{`${item.name}: ${item.work_hours} h of work, ${item.usage_hours} h of use per month, importance ${item.importance}/5, ${item.quadrant}`}</title>
              <circle cx={cx} cy={cy} r={16} fill="transparent" />
              <circle cx={cx} cy={cy} r={3 + item.importance} fill="var(--accent)" stroke="var(--surface)" strokeWidth={2} />
              <text className="chart-label" x={nearRight ? cx - 11 : cx + 11} y={cy + 3}
                    textAnchor={nearRight ? 'end' : 'start'}>
                {item.name.length > 18 ? `${item.name.slice(0, 17)}…` : item.name}
              </text>
            </g>
          );
        })}
      </svg>
      <figcaption className="chart-caption">
        {items.length > 1 && 'The dashed lines are the medians of your items. '}A larger point is more important to you.
      </figcaption>
    </figure>
  );
}

export function PurchasesSection({ client, csrfToken, bootstrap, onChanged }: {
  client: ApiClient;
  csrfToken: string | null;
  bootstrap: Bootstrap | null;
  onChanged: () => Promise<void>;
}) {
  const [data, setData] = useState<PurchasesResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  // One panel at a time: 'edit' without an item means a new item.
  const [panel, setPanel] = useState<{ kind: 'edit' | 'buy' | 'delete'; item: PurchaseItem | null } | null>(null);
  const [form, setForm] = useState(EMPTY_FORM);

  async function reload() {
    try {
      setData(await client.purchases());
      setLoadError(null);
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : 'Could not load planned purchases');
    }
  }

  const { busy, error, message, run } = usePlanActions('purchase', async () => {
    await Promise.all([reload(), onChanged()]);
  });

  useEffect(() => { void reload(); }, [client]);

  const categories = bootstrap?.taxonomy.categories ?? [];
  const category = form.category || categories[0] || '';
  const currencies = Object.keys(bootstrap?.rates ?? {}).sort();
  const open = data?.items.filter((item) => item.status !== 'bought') ?? [];
  const bought = data?.items.filter((item) => item.status === 'bought') ?? [];
  const placed = open.filter((item) => item.quadrant !== null);
  const editing = panel?.kind === 'edit' ? panel.item : null;

  function openForm(item: PurchaseItem | null) {
    setPanel({ kind: 'edit', item });
    setForm(item ? {
      name: item.name, category: item.category, price: String(item.price), currency: item.currency,
      usage: String(item.usage_hours), importance: String(item.importance), notes: item.notes,
      funding: fundingChoice(item), newGoal: '', newTarget: '0',
    } : EMPTY_FORM);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !panel) return;
    const { kind, item } = panel;
    const result = await run(`${kind}:${item?.id ?? 'new'}`, (key) => {
      if (item && kind === 'buy') return client.buyPurchase(item.id, csrfToken, item.revision, key);
      if (item && kind === 'delete') return client.deletePurchase(item.id, csrfToken, item.revision, key);
      const goal = form.funding.startsWith('goal:');
      const body: PurchaseInput = {
        name: form.name.trim(), category, price: Number(form.price), currency: form.currency,
        usage_hours: Number(form.usage), importance: Number(form.importance),
        status: item?.status ?? 'wishlist', notes: form.notes,
        funding_source: goal ? 'savings_goal'
          : (form.funding || null) as PurchaseInput['funding_source'],
        funding_goal_ref: goal ? form.funding.slice('goal:'.length) : null,
        ...(form.funding === 'new_goal' && {
          new_goal_name: form.newGoal.trim(), new_goal_target_eur: Number(form.newTarget),
        }),
      };
      return item ? client.updatePurchase(item.id, body, csrfToken, item.revision, key)
        : client.createPurchase(body, csrfToken, key);
    });
    if (result !== 'failed') setPanel(null);
  }

  function setStatus(item: PurchaseItem, status: PurchaseItem['status']) {
    if (!csrfToken) return;
    void run(`status:${item.id}`, (key) => client.updatePurchase(item.id, {
      name: item.name, category: item.category, price: item.price, currency: item.currency,
      usage_hours: item.usage_hours, importance: item.importance, status, notes: item.notes,
      funding_source: item.funding_source, funding_goal_ref: item.funding_goal_ref,
    }, csrfToken, item.revision, key));
  }

  function refund(item: PurchaseItem) {
    if (!csrfToken) return;
    void run(`refund:${item.id}`, (key) =>
      client.refundPurchase(item.id, csrfToken, item.revision, key));
  }

  // The scope holds the new state, so another change never reuses its key.
  function saveOrder(category: string, ids: string[]) {
    if (!csrfToken || !data) return;
    void run(`reorder:${category}:${ids.join()}`, (key) => client.reorderPurchases(
      { category, ids }, csrfToken, data.order_revision, key));
  }

  function saveLayout(layout: CategoryLayout) {
    if (!csrfToken || !data) return;
    void run(`layout:${JSON.stringify(layout)}`, (key) => client.savePlanLayout(
      'big_purchases', layout, csrfToken, data.layout_revision, key));
  }

  const price = (item: PurchaseItem) =>
    fromRecord(item.price_eur, item.price, item.currency);

  return (
    <section className="panel">
      <h2 id="purchases-heading">Planned purchases</h2>
      {data && (
        <p className="muted">
          {data.hourly_rate_source === 'none'
            ? 'Add hourly income or a salary to see how many hours of work an item costs.'
            : `One hour of work is ${fromEur(data.hourly_rate_eur)}, ${RATE_LABELS[data.hourly_rate_source]}.`}
        </p>
      )}
      {panel?.kind === 'edit' && (
        <form className="state-card activity-form" onSubmit={submit}
              aria-label={editing ? `Edit ${editing.name}` : 'New planned purchase'}>
          <h3>{editing ? `Edit ${editing.name}` : 'New planned purchase'}</h3>
          {editing?.status === 'bought' && <p>The expense that you logged for this item does not change.</p>}
          <label htmlFor="purchase-name">Item name</label>
          <input id="purchase-name" value={form.name} maxLength={120} required
                 onChange={(event) => setForm({ ...form, name: event.target.value })} />
          <label htmlFor="purchase-category">Item category</label>
          <select id="purchase-category" value={category}
                  onChange={(event) => setForm({ ...form, category: event.target.value })}>
            {withCurrent(categories, category).map((option) => <option key={option}>{option}</option>)}
          </select>
          <div className="inline-form">
            <div>
              <label htmlFor="purchase-price">Price</label>
              <input id="purchase-price" type="number" min="0.01" step="0.01" value={form.price} required
                     onChange={(event) => setForm({ ...form, price: event.target.value })} />
            </div>
            <div>
              <label htmlFor="purchase-currency">Price currency</label>
              <select id="purchase-currency" value={form.currency}
                      onChange={(event) => setForm({ ...form, currency: event.target.value })}>
                {withCurrent(currencies, form.currency).map((option) => <option key={option}>{option}</option>)}
              </select>
            </div>
          </div>
          <div className="inline-form">
            <div>
              <label htmlFor="purchase-usage">Expected use (hours per month)</label>
              <input id="purchase-usage" type="number" min="0" max="744" step="0.1" value={form.usage} required
                     onChange={(event) => setForm({ ...form, usage: event.target.value })} />
            </div>
            <div>
              <label htmlFor="purchase-importance">Importance (1 to 5)</label>
              <input id="purchase-importance" type="number" min="1" max="5" value={form.importance} required
                     onChange={(event) => setForm({ ...form, importance: event.target.value })} />
            </div>
          </div>
          {editing?.status !== 'bought' && (
            <>
              <label htmlFor="purchase-funding">Pay from</label>
              <select id="purchase-funding" value={form.funding}
                      onChange={(event) => setForm({ ...form, funding: event.target.value })}>
                <option value="">No choice yet</option>
                <option value="unallocated">Unallocated funds</option>
                {data?.goals.map((goal) => <option key={goal.ref} value={`goal:${goal.ref}`}>{goal.name}</option>)}
                {form.funding.startsWith('goal:') && !data?.goals.some((goal) => form.funding === `goal:${goal.ref}`)
                  && <option value={form.funding}>Savings goal that no longer exists</option>}
                <option value="new_goal">New savings goal…</option>
              </select>
            </>
          )}
          {form.funding === 'new_goal' && (
            <div className="inline-form">
              <div>
                <label htmlFor="purchase-new-goal">New goal name</label>
                <input id="purchase-new-goal" value={form.newGoal} maxLength={80} required
                       onChange={(event) => setForm({ ...form, newGoal: event.target.value })} />
              </div>
              <div>
                <label htmlFor="purchase-new-target">Goal target (EUR)</label>
                <input id="purchase-new-target" type="number" min="0" step="0.01" value={form.newTarget} required
                       onChange={(event) => setForm({ ...form, newTarget: event.target.value })} />
              </div>
            </div>
          )}
          <label htmlFor="purchase-notes">Item notes</label>
          <input id="purchase-notes" value={form.notes} maxLength={500}
                 onChange={(event) => setForm({ ...form, notes: event.target.value })} />
          <button type="submit" disabled={!csrfToken || busy || !category}>Save item</button>
          <button type="button" onClick={() => setPanel(null)}>Cancel</button>
        </form>
      )}
      {panel?.item && panel.kind !== 'edit' && (
        <form className="state-card activity-form" onSubmit={submit}
              aria-label={`${panel.kind === 'buy' ? 'Buy' : 'Delete'} ${panel.item.name}`}>
          <h3>{panel.kind === 'buy' ? 'Buy' : 'Delete'} {panel.item.name}?</h3>
          {panel.kind === 'buy' ? (
            <p>
              {panel.item.buy_price_eur === null
                ? `There is no exchange rate for ${panel.item.currency}. Edit the item and choose another currency first.`
                : `This logs an expense of ${fromEur(panel.item.buy_price_eur)} with today's date.`}
              {panel.item.funding_summary && ` ${panel.item.funding_summary}.`}
            </p>
          ) : (
            <p>
              This cannot be undone.
              {panel.item.status === 'bought' && ' The expense remains, and a refund is then no longer possible.'}
            </p>
          )}
          <button type="submit" disabled={!csrfToken || busy || (panel.kind === 'buy' && panel.item.buy_price_eur === null)}>
            {panel.kind === 'buy' ? 'Log expense' : 'Delete item'}
          </button>
          <button type="button" onClick={() => setPanel(null)}>Cancel</button>
        </form>
      )}
      {!panel && <button type="button" onClick={() => openForm(null)}>New planned purchase</button>}
      {(error ?? loadError) && <ErrorState message={(error ?? loadError) as string} />}
      {message && <p className="state-card" role="status">{message}</p>}
      {data && open.length === 0 && <EmptyState message="No planned purchases." />}
      {data && placed.length > 0 && <PriorityMatrix data={data} items={placed} />}
      {open.length > 0 && (
        <div className="table-scroll">
          <table aria-label="Planned purchases" className="import-table">
            <thead>
              <tr>
                <th scope="col">Item</th><th scope="col">Price</th>
                <th scope="col">Priority</th><th scope="col">Status</th><th scope="col">Actions</th>
              </tr>
            </thead>
            <CategoryRows items={open} nameOf={(item) => item.name} columns={5}
                          collapsed={data?.collapsed_groups ?? []} disabled={!csrfToken || busy}
                          onOrder={saveOrder} onLayout={saveLayout}>
              {(item, moveButtons) => (
                <>
                  <td>
                    {item.name}
                    <br /><small className="muted">
                      Importance {item.importance}/5 · {item.usage_hours} h per month
                      {item.funding_summary && <><br />{item.funding_summary}</>}
                      {item.notes && <><br />{item.notes}</>}
                    </small>
                  </td>
                  <td>
                    {price(item)}
                    {item.work_hours !== null && <><br /><small className="muted">{item.work_hours} h of work</small></>}
                  </td>
                  <td>{item.quadrant ?? '—'}</td>
                  <td>
                    <select aria-label={`Status of ${item.name}`} value={item.status} disabled={!csrfToken || busy}
                            onChange={(event) => setStatus(item, event.target.value as PurchaseItem['status'])}>
                      <option value="wishlist">Wishlist</option>
                      <option value="saving">Saving</option>
                    </select>
                  </td>
                  <td>
                    <div className="activity-actions">
                      <button type="button" disabled={busy} aria-label={`Buy ${item.name}`}
                              onClick={() => setPanel({ kind: 'buy', item })}>Buy</button>
                      <button type="button" disabled={busy} aria-label={`Edit ${item.name}`}
                              onClick={() => openForm(item)}>Edit</button>
                      <button type="button" disabled={busy} aria-label={`Delete ${item.name}`}
                              onClick={() => setPanel({ kind: 'delete', item })}>Delete</button>
                      {moveButtons}
                    </div>
                  </td>
                </>
              )}
            </CategoryRows>
          </table>
        </div>
      )}
      {bought.length > 0 && (
        <details>
          <summary>Bought items ({bought.length})</summary>
          {bought.map((item) => (
            <article className="activity-row" key={item.id}>
              <span>{item.name}<small className="muted">{' · '}{item.category}{' · '}{price(item)}</small></span>
              <span>
                <button type="button" disabled={busy} aria-label={`Refund ${item.name}`}
                        title="Removes the expense, returns the money and restores the item"
                        onClick={() => refund(item)}>Refund and restore</button>
                {' '}
                <button type="button" disabled={busy} aria-label={`Edit ${item.name}`}
                        onClick={() => openForm(item)}>Edit</button>
                {' '}
                <button type="button" disabled={busy} aria-label={`Delete ${item.name}`}
                        onClick={() => setPanel({ kind: 'delete', item })}>Delete</button>
              </span>
            </article>
          ))}
        </details>
      )}
    </section>
  );
}
