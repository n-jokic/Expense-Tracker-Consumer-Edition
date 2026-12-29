import { ChartBar, Donut } from 'lucide-react';
import { useState } from 'react';
import type { HomeChartsResponse } from '../api/client';
import { EmptyState } from '../components/States';
import { CHART_PALETTE } from '../components/charts';
import { fromEur } from './money';
import './spending-mix.css';

type CategoryRows = HomeChartsResponse['category_totals'];

const formatPercent = new Intl.NumberFormat('en-US', {
  style: 'percent',
  maximumFractionDigits: 1,
});

function shareLabel(share: number) {
  return share > 0 && share < 0.001 ? '<0.1%' : formatPercent.format(share);
}

export function SpendingMix({ rows }: { rows: CategoryRows }) {
  const [view, setView] = useState<'donut' | 'bars'>('donut');
  const [selected, setSelected] = useState<string | null>(null);
  const [hovered, setHovered] = useState<string | null>(null);
  const [focused, setFocused] = useState<string | null>(null);

  const positiveTotal = rows.reduce((total, row) => total + Math.max(0, row.amount_eur), 0);
  const netTotal = rows.reduce((total, row) => total + row.amount_eur, 0);
  const hasNegative = rows.some((row) => row.amount_eur < 0);
  const showBars = view === 'bars' || positiveTotal === 0;
  const categoryLabel = ({ category, amount_eur }: CategoryRows[number]) => `${category} ${fromEur(amount_eur)}`;
  const ranked = [...rows].sort((a, b) => b.amount_eur - a.amount_eur).map((row, index) => ({
    ...row,
    label: categoryLabel(row),
    color: row.amount_eur === 0 ? 'var(--muted)' : CHART_PALETTE[index % CHART_PALETTE.length],
    share: positiveTotal > 0 && row.amount_eur >= 0 ? row.amount_eur / positiveTotal : null,
  }));
  const positive = ranked.filter((row) => row.amount_eur > 0);
  const active = ranked.find((row) => row.category === (hovered ?? focused ?? selected));
  const min = Math.min(0, ranked.at(-1)?.amount_eur ?? 0);
  const max = Math.max(0, ranked[0]?.amount_eur ?? 0);
  const barPosition = (amount: number) => (amount - min) / (max - min || 1) * 100;
  const zero = barPosition(0);
  let offset = 0;

  function selectCategory(category: string) {
    setSelected((previous) => previous === category ? null : category);
  }

  return (
    <section className="panel spending-mix">
      <header className="spending-mix__header">
        <h2>Spending by category</h2>
        {positiveTotal > 0 && (
          <div className="spending-mix__view" role="group" aria-label="Spending chart view">
            <button type="button" aria-label="Donut chart" aria-pressed={!showBars} title="Donut chart" onClick={() => setView('donut')}>
              <Donut size={16} aria-hidden="true" />
            </button>
            <button type="button" aria-label="Bar chart" aria-pressed={showBars} title="Bar chart" onClick={() => setView('bars')}>
              <ChartBar size={16} aria-hidden="true" />
            </button>
          </div>
        )}
      </header>
      {rows.length === 0 ? <EmptyState message="No expenses for this period." /> : (
        <>
          <div className="spending-mix__layout" data-bars={showBars}>
            {showBars ? (
              <div className="spending-mix__summary">
                <span>{hasNegative ? 'Net spending' : 'Total spending'}</span>
                <strong>{fromEur(netTotal)}</strong>
              </div>
            ) : (
              <div className="spending-mix__donut">
                <svg viewBox="0 0 144 144" role="img" aria-label={`Spending by category: ${rows.map(categoryLabel).join('; ')}`}>
                  <circle className="spending-mix__track" cx="72" cy="72" r="59" />
                  <g transform="rotate(-90 72 72)">
                    {positive.map((row) => {
                      const length = row.amount_eur / positiveTotal * 100;
                      const gap = positive.length > 1 ? Math.min(0.85, length / 4) : 0;
                      const start = offset + gap / 2;
                      offset += length;
                      return (
                        <circle
                          key={row.category}
                          className="spending-mix__slice"
                          data-active={active ? active.category === row.category : undefined}
                          cx="72"
                          cy="72"
                          r="59"
                          pathLength="100"
                          stroke={row.color}
                          strokeDasharray={`${length - gap} ${100 - length + gap}`}
                          strokeDashoffset={-start}
                          onPointerEnter={(event) => { if (event.pointerType !== 'touch') setHovered(row.category); }}
                          onPointerLeave={() => setHovered(null)}
                          onClick={() => selectCategory(row.category)}
                        />
                      );
                    })}
                  </g>
                </svg>
                <div className="spending-mix__center">
                  <strong>{active ? active.share === null ? fromEur(active.amount_eur) : shareLabel(active.share) : fromEur(positiveTotal)}</strong>
                  <span title={active?.category}>{active?.category ?? (hasNegative ? 'Positive spending' : 'Total spending')}</span>
                </div>
              </div>
            )}
            <ul className="spending-mix__legend" aria-label="Category totals">
              {ranked.map((row) => {
                const end = barPosition(row.amount_eur);
                const share = row.share === null ? null : shareLabel(row.share);
                return (
                  <li key={row.category}>
                    <button
                      className="spending-mix__category"
                      type="button"
                      aria-pressed={selected === row.category}
                      data-active={active?.category === row.category}
                      onPointerEnter={(event) => { if (event.pointerType !== 'touch') setHovered(row.category); }}
                      onPointerLeave={() => setHovered(null)}
                      onFocus={() => setFocused(row.category)}
                      onBlur={() => setFocused(null)}
                      onClick={() => selectCategory(row.category)}
                    >
                      <i className="spending-mix__swatch" style={{ background: row.color }} aria-hidden="true" />
                      <span className="spending-mix__name">{row.label}</span>
                      {share && <span className="spending-mix__share">{share}</span>}
                      {showBars && (
                        <span className="spending-mix__bar" aria-hidden="true">
                          {row.amount_eur !== 0 && (
                            <i style={{ left: `${Math.min(zero, end)}%`, width: `${Math.abs(end - zero)}%`, background: row.color }} />
                          )}
                          {hasNegative && <b style={{ left: `${zero}%` }} />}
                        </span>
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
          {hasNegative && positiveTotal > 0 && (
            <p className="spending-mix__note">
              {!showBars && <>Net spending {fromEur(netTotal)}. </>}
              Shares use positive category totals.
            </p>
          )}
        </>
      )}
    </section>
  );
}
