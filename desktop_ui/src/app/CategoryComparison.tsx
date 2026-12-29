import { useId, useState } from 'react';
import { ChevronDown } from 'lucide-react';
import type { InsightsOverview } from '../api/client';
import { EmptyState, LoadingState } from '../components/States';
import { fromEur } from './money';
import './category-comparison.css';

type Category = InsightsOverview['categories'][number];
type View = 'spending' | 'change';

const CHART_LIMIT = 4;

function availableAmount(value: number | null | undefined) {
  return value != null && Number.isFinite(value) ? value : null;
}

function categoryAmounts(item: Category) {
  const current = availableAmount(item.current_eur);
  const previous = availableAmount(item.previous_eur);
  const difference = current === null || previous === null ? null : availableAmount(current - previous);
  const change = difference !== null && fromEur(difference) === fromEur(0) ? 0 : difference;
  return { item, name: item.category?.trim() || 'Uncategorized', current, previous, change };
}

type CategoryAmounts = ReturnType<typeof categoryAmounts>;

function tableChange({ current, previous, change, item }: CategoryAmounts) {
  if (current === null || previous === null || change === null) return 'Unavailable';
  if (previous === 0) return current === 0 ? 'No spend' : 'No prior spend';
  if (change === 0) return '— 0%';
  const percent = Math.abs(availableAmount(item.change_pct) ?? (change / previous) * 100);
  return `${change > 0 ? '▲' : '▼'} ${percent.toFixed(1)}%`;
}

function ScaleBar({ value, min, max, kind, showZero }: {
  value: number | null;
  min: number;
  max: number;
  kind: 'current' | 'previous' | 'increase' | 'decrease';
  showZero: boolean;
}) {
  const span = max - min || 1;
  const zero = (-min / span) * 100;
  const end = value === null ? zero : ((value - min) / span) * 100;
  return (
    <span aria-hidden="true" className="category-comparison__track">
      {showZero ? <span className="category-comparison__zero" style={{ insetInlineStart: `${zero}%` }} /> : null}
      {value !== null && value !== 0 ? (
        <span className="category-comparison__fill" data-kind={kind}
          style={{ insetInlineStart: `${Math.min(zero, end)}%`, width: `${Math.abs(end - zero)}%` }} />
      ) : null}
    </span>
  );
}

function Amount({ value, label, signed = false }: { value: number | null; label: string; signed?: boolean }) {
  return (
    <span className="category-comparison__amount">
      <span className="category-comparison__visually-hidden">{label}: </span>
      {value === null ? <><span aria-hidden="true">—</span><span className="category-comparison__visually-hidden">Unavailable</span></> : (
        `${signed && value > 0 ? '+' : ''}${fromEur(value)}`
      )}
    </span>
  );
}

export function CategoryComparison({ categories, unavailable = false }: { categories: Category[] | null; unavailable?: boolean }) {
  const heading = useId();
  const [view, setView] = useState<View>('spending');
  const rows = (categories ?? []).map(categoryAmounts);
  const active = rows.filter(({ current, previous }) => (current ?? 0) !== 0 || (previous ?? 0) !== 0);
  const byChange = active.filter(({ change }) => change !== null).sort((a, b) => (
    Math.abs(b.change ?? 0) - Math.abs(a.change ?? 0) || a.name.localeCompare(b.name)
  ));
  const biggest = byChange[0];
  const bySpending = [...active].sort((a, b) => (
    (b.current ?? -Infinity) - (a.current ?? -Infinity)
    || (b.previous ?? -Infinity) - (a.previous ?? -Infinity)
    || a.name.localeCompare(b.name)
  ));
  const isChange = view === 'change';
  const chartRows = (isChange ? byChange : bySpending).slice(0, CHART_LIMIT);
  const values = chartRows.flatMap(({ current, previous }) => [current ?? 0, previous ?? 0]);
  const changeLimit = Math.abs(biggest?.change ?? 0) || 1;
  const min = isChange ? -changeLimit : Math.min(0, ...values);
  const max = isChange ? changeLimit : Math.max(0, ...values);

  return (
    <section className="category-comparison panel" aria-labelledby={heading}>
      <div className="category-comparison__heading">
        <h2 id={heading}>Category comparison</h2>
        {active.length > 0 ? (
          <div className="category-comparison__modes" role="group" aria-label="Category chart view">
            <button type="button" aria-pressed={!isChange} onClick={() => setView('spending')}>Spending</button>
            <button type="button" aria-pressed={isChange} onClick={() => setView('change')}>Change</button>
          </div>
        ) : null}
      </div>
      {unavailable ? <p className="category-comparison__empty">Category comparison is unavailable.</p> :
        categories === null ? <LoadingState message="Loading category comparison…" /> :
        active.length === 0 ? <EmptyState message={rows.some(({ current, previous }) => current === null || previous === null)
          ? 'No category spending amounts are available to chart.' : 'No category spending in either month.'} /> : (
          <>
            <p className="category-comparison__observation">
              {biggest?.change ? <><strong>{biggest.name}</strong> changed the most, with spending {biggest.change > 0 ? 'up' : 'down'} <strong>{fromEur(Math.abs(biggest.change))}</strong>.</> : biggest
                ? 'Category spending was steady where both months have data.'
                : 'A change needs amounts for both months.'}
            </p>
            {chartRows.length === 0 ? <EmptyState message="No categories have amounts for both months." /> : (
              <>
                <div className="category-comparison__legend">
                  <span><i aria-hidden="true" data-kind={isChange ? 'decrease' : 'current'} />{isChange ? 'Less spent' : 'This month'}</span>
                  <span><i aria-hidden="true" data-kind={isChange ? 'increase' : 'previous'} />{isChange ? 'More spent' : 'Last month'}</span>
                </div>
                <ol role="list" aria-label={isChange ? 'Categories ranked by largest spending change' : 'Categories ranked by spending this month'} className="category-comparison__chart">
                  {chartRows.map(({ name, item, current, previous, change }) => (
                    <li key={item.category}>
                      <span className="category-comparison__name">{name}</span>
                      <div className="category-comparison__series">
                        {isChange ? (
                          <div className="category-comparison__measure">
                            <ScaleBar value={change} min={min} max={max} kind={(change ?? 0) < 0 ? 'decrease' : 'increase'} showZero />
                            <Amount value={change} label="Change" signed />
                          </div>
                        ) : (
                          <>
                            <div className="category-comparison__measure">
                              <ScaleBar value={current} min={min} max={max} kind="current" showZero={min < 0} />
                              <Amount value={current} label="This month" />
                            </div>
                            <div className="category-comparison__measure">
                              <ScaleBar value={previous} min={min} max={max} kind="previous" showZero={min < 0} />
                              <Amount value={previous} label="Last month" />
                            </div>
                          </>
                        )}
                      </div>
                    </li>
                  ))}
                </ol>
              </>
            )}
          </>
        )}
      {rows.length > 0 ? (
        <details className="category-comparison__details">
          <summary>View all {rows.length} {rows.length === 1 ? 'category' : 'categories'} <ChevronDown aria-hidden="true" size={15} /></summary>
          <div className="table-scroll" tabIndex={0} role="region" aria-label="Category comparison details">
            <table aria-label="Categories by month">
              <thead><tr><th scope="col">Category</th><th scope="col">This month</th><th scope="col">Last month</th><th scope="col">Change</th></tr></thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.item.category}>
                    <th scope="row">{row.name}</th>
                    <td>{row.current === null ? 'Unavailable' : fromEur(row.current)}</td>
                    <td>{row.previous === null ? 'Unavailable' : fromEur(row.previous)}</td>
                    <td>{tableChange(row)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}
    </section>
  );
}
