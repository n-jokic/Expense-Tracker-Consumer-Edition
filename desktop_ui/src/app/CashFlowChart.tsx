import { useEffect, useId, useRef, useState, type CSSProperties, type KeyboardEvent } from 'react';
import { ChartColumn, ChartNoAxesCombined } from 'lucide-react';
import type { ApiClient, HomeChartsResponse } from '../api/client';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import { fromEur } from './money';
import { todayIso } from './planActions';
import './cash-flow-chart.css';

type Trend = HomeChartsResponse['monthly_trend'];
type MonthCount = 6 | 12;
type ChartMode = 'bars' | 'lines';
type ChartResult = { client: ApiClient; months: MonthCount; version: number } &
  ({ trend: Trend; error?: never } | { trend?: never; error: string });

const series = [
  { label: 'Income', key: 'income_eur' },
  { label: 'Spending', key: 'expenses_eur' },
] as const;

const shortMonth = new Intl.DateTimeFormat('en', { month: 'short' });
const fullMonth = new Intl.DateTimeFormat('en', { month: 'long', year: 'numeric' });

function rollingPeriod(months: MonthCount): string {
  const today = todayIso();
  const [year, month] = today.split('-').map(Number);
  const first = year * 12 + month - months;
  return `${Math.floor(first / 12)}-${String(first % 12 + 1).padStart(2, '0')}-01..${today}`;
}

function chartScale(trend: Trend) {
  const values = trend.flatMap((row) => [row.income_eur, row.expenses_eur]);
  const low = Math.min(0, ...values);
  const high = Math.max(0, ...values);
  if (low === high) return { ticks: [0], y: () => 100 };

  const roughStep = Math.max(0.01, (high - low) / 4);
  const unit = 10 ** Math.floor(Math.log10(roughStep));
  const step = ([1, 2, 5, 10].find((factor) => factor * unit >= roughStep) ?? 10) * unit;
  const first = Math.floor(low / step);
  const last = Math.ceil(high / step);
  return {
    ticks: Array.from({ length: last - first + 1 }, (_, index) => (last - index) * step),
    y: (value: number) => (last - value / step) / (last - first) * 100,
  };
}

function CashFlowPlot({ trend, mode }: { trend: Trend; mode: ChartMode }) {
  const [activeIndex, setActiveIndex] = useState<number | null>(null);
  const [tabIndex, setTabIndex] = useState(0);
  const monthButtons = useRef<Array<HTMLButtonElement | null>>([]);
  const { ticks, y } = chartScale(trend);
  const baseline = y(0);
  const allZero = ticks.length === 1;
  const x = (index: number) => (index + 0.5) / trend.length * 100;
  const active = activeIndex === null ? undefined : trend[activeIndex];

  function handleMonthKey(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    if (event.key === 'Escape') {
      setActiveIndex(null);
      return;
    }
    const monthByKey: Record<string, number | undefined> = {
      ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: trend.length - 1,
    };
    const next = monthByKey[event.key];
    if (next === undefined) return;
    event.preventDefault();
    monthButtons.current[Math.max(0, Math.min(trend.length - 1, next))]?.focus();
  }

  return (
    <div className="cash-flow-chart__plot">
      <div className="cash-flow-chart__axis" aria-hidden="true" data-empty={allZero}>
        {ticks.map((tick) => <span key={tick}>{fromEur(tick).replace(/\.00$/, '')}</span>)}
      </div>
      <div className="cash-flow-chart__graph" onPointerLeave={(event) => {
        if (event.pointerType !== 'touch') setActiveIndex(null);
      }}>
        <div className="cash-flow-chart__grid" aria-hidden="true">
          {ticks.map((tick) => <span key={tick} data-baseline={tick === 0} style={{ top: `${y(tick)}%` }} />)}
        </div>
        {allZero && <p className="cash-flow-chart__zero">No income or spending in this range.</p>}
        {mode === 'lines' && !allZero && trend.length > 1 && (
          <svg className="cash-flow-chart__lines" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
            {series.map(({ key }) => {
              const points = trend.map((row, index) => `${x(index)},${y(row[key])}`).join(' ');
              return <polygon key={key} className="cash-flow-chart__area" data-series={key}
                points={`${x(0)},${baseline} ${points} ${x(trend.length - 1)},${baseline}`} />;
            })}
            {series.map(({ key }) => <polyline key={key} data-series={key} vectorEffect="non-scaling-stroke"
              points={trend.map((row, index) => `${x(index)},${y(row[key])}`).join(' ')} />)}
          </svg>
        )}
        <div className="cash-flow-chart__months" role="group" aria-label="Monthly cash flow" data-months={trend.length}>
          {trend.map((row, index) => {
            const date = new Date(`${row.month}-01T00:00`);
            const net = row.income_eur - row.expenses_eur;
            return (
              <button key={row.month} type="button" className="cash-flow-chart__month" data-active={activeIndex === index}
                aria-label={`${fullMonth.format(date)}. Income ${fromEur(row.income_eur)}. Spending ${fromEur(row.expenses_eur)}. Net ${fromEur(net)}.`}
                tabIndex={tabIndex === index ? 0 : -1} ref={(node) => { monthButtons.current[index] = node; }}
                onFocus={() => { setTabIndex(index); setActiveIndex(index); }}
                onBlur={() => setActiveIndex((current) => current === index ? null : current)}
                onPointerEnter={(event) => { if (event.pointerType !== 'touch') setActiveIndex(index); }}
                onClick={() => setActiveIndex(index)} onKeyDown={(event) => handleMonthKey(event, index)}>
                <span className="cash-flow-chart__marks" aria-hidden="true">
                  {series.map(({ key }) => {
                    const amount = row[key];
                    const position = y(amount);
                    return mode === 'bars'
                      ? amount !== 0 && <i key={key} className="cash-flow-chart__bar" data-series={key} data-negative={amount < 0}
                        style={{ top: `${Math.min(position, baseline)}%`, height: `${Math.abs(position - baseline)}%` }} />
                      : (activeIndex === index || (!allZero && trend.length === 1)) &&
                        <i key={key} className="cash-flow-chart__point" data-series={key} style={{ top: `${position}%` }} />;
                  })}
                </span>
                <span className="cash-flow-chart__month-label" aria-hidden="true">{shortMonth.format(date)}</span>
              </button>
            );
          })}
        </div>
        {active && activeIndex !== null && (
          <div className="cash-flow-chart__tooltip" aria-hidden="true" style={{ '--month-center': `${x(activeIndex)}%` } as CSSProperties}>
            <strong>{fullMonth.format(new Date(`${active.month}-01T00:00`))}</strong>
            <dl>
              {series.map(({ key, label }) => (
                <div key={key}><dt><i data-series={key} />{label}</dt><dd>{fromEur(active[key])}</dd></div>
              ))}
              <div><dt>Net</dt><dd>{fromEur(active.income_eur - active.expenses_eur)}</dd></div>
            </dl>
          </div>
        )}
      </div>
    </div>
  );
}

export function CashFlowChart({ client, version }: { client: ApiClient; version: number }) {
  const headingId = useId();
  const [months, setMonths] = useState<MonthCount>(6);
  const [mode, setMode] = useState<ChartMode>('bars');
  const [result, setResult] = useState<ChartResult | null>(null);

  useEffect(() => {
    let active = true;
    client.homeCharts(rollingPeriod(months))
      .then(({ monthly_trend: trend }) => { if (active) setResult({ client, months, version, trend }); })
      .catch((reason: unknown) => {
        if (active) setResult({ client, months, version, error: reason instanceof Error ? reason.message : 'Could not load cash flow.' });
      });
    return () => { active = false; };
  }, [client, months, version]);

  const response = result?.client === client && result.months === months && result.version === version ? result : null;
  return (
    <section className="panel cash-flow-chart" aria-labelledby={headingId}>
      <header className="cash-flow-chart__header">
        <div>
          <h2 id={headingId}>Cash flow</h2>
          <p>Income and spending through today</p>
        </div>
        <div className="cash-flow-chart__controls">
          <div className="cash-flow-chart__mode" role="group" aria-label="Cash flow chart type">
            <button type="button" aria-label="Bar chart" title="Bar chart" aria-pressed={mode === 'bars'} onClick={() => setMode('bars')}>
              <ChartColumn size={16} aria-hidden="true" />
            </button>
            <button type="button" aria-label="Line chart" title="Line chart" aria-pressed={mode === 'lines'} onClick={() => setMode('lines')}>
              <ChartNoAxesCombined size={16} aria-hidden="true" />
            </button>
          </div>
          <select aria-label="Cash flow range" value={months} onChange={(event) => setMonths(event.target.value === '12' ? 12 : 6)}>
            <option value="6">Last 6 months</option>
            <option value="12">Last 12 months</option>
          </select>
        </div>
      </header>
      {response?.trend?.length ? (
        <>
          <div className="cash-flow-chart__legend">
            {series.map(({ key, label }) => <span key={key}><i data-series={key} />{label}</span>)}
          </div>
          <CashFlowPlot key={`${months}:${version}`} trend={response.trend} mode={mode} />
        </>
      ) : (
        <div className="cash-flow-chart__status">
          {!response ? <LoadingState message="Loading cash flow…" />
            : response.trend ? <EmptyState message="No income or spending in this range." />
              : <ErrorState message={response.error} />}
        </div>
      )}
    </section>
  );
}
