import { useEffect, useId, useState } from 'react';
import type { ApiClient, DailySpending } from '../api/client';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import { fromEur } from './money';

const monthName = (iso: string) => new Date(iso + 'T00:00').toLocaleString('en', { month: 'short' });

function running(values: number[]) {
  let cents = 0;
  return values.map(value => (cents += Math.round(value * 100)) / 100);
}

function PacePlot({ data }: { data: DailySpending }) {
  const gradient = useId();
  const [calendar, setCalendar] = useState(false);
  const [day, setDay] = useState<number | null>(null);
  const current = running(data.current_eur);
  const previous = running(data.previous_eur);
  const month = monthName(data.through);
  const last = monthName(data.previous_start);
  const offset = (new Date(data.through.slice(0, 7) + '-01T00:00').getDay() + 6) % 7;
  const peak = Math.max(...data.current_eur.map(Math.abs));
  const biggest = Math.max(...data.current_eur);
  const count = Math.max(current.length, previous.length);
  const comparable = Math.min(current.length, previous.length);
  const difference = Number((current[comparable - 1] - previous[comparable - 1]).toFixed(2));
  const index = (day ?? (calendar && biggest > 0 ? data.current_eur.indexOf(biggest) + 1 : comparable)) - 1;
  const ceiling = Math.max(0, ...current, ...previous);
  const floor = Math.min(0, ...current, ...previous);
  const x = (i: number) => i / (count - 1) * 100;
  const y = (v: number) => 100 - (v - floor) / (ceiling - floor || 1) * 100;
  const points = (series: number[]) => series.map((v, i) => x(i) + ',' + y(v)).join(' ');
  const value = (values: number[]) => index < values.length ? fromEur(values[index]) : '—';
  const readout = calendar
    ? month + ' ' + (index + 1) + ' · ' + value(data.current_eur)
    : 'Day ' + (index + 1) + ' · ' + month + ' ' + value(current) + ' · ' + last + ' ' + value(previous);
  const empty = peak === 0 && previous.every(v => v === 0);
  const ticks = [0, 6, 13, 20, count - 1];

  return (
    <>
      <header className="pace-head">
        <h2>Spending pace</h2>
        <div className="pace-mode" role="group" aria-label="Spending pace view">
          <button type="button" aria-pressed={!calendar} onClick={() => { setDay(null); setCalendar(false); }}>Cumulative</button>
          <button type="button" aria-pressed={calendar} onClick={() => { setDay(null); setCalendar(true); }}>Calendar</button>
        </div>
      </header>
      {empty ? <EmptyState message="No spending recorded this month or last month." /> : (
        <>
          <p className="pace-summary">
            {calendar ? (biggest > 0
              ? <>Highest spending on {month} {data.current_eur.indexOf(biggest) + 1} · <b>{fromEur(biggest)}</b></>
              : 'No positive spending this month.')
              : difference === 0 ? <>Same spending as {last} through day {comparable}</>
              : <><b>{fromEur(Math.abs(difference))} {difference > 0 ? 'more' : 'less'}</b> than {last} through day {comparable}</>}
          </p>
          {calendar ? (
            <div className="pace-calendar" role="group" aria-label={month + ' daily spending'}>
              {['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map(name => <span key={name}>{name}</span>)}
              {data.current_eur.map((amount, i) => (
                <button type="button" key={i} aria-pressed={i === index}
                  aria-label={month + ' ' + (i + 1) + ', ' + fromEur(amount)}
                  style={{
                    gridColumnStart: i === 0 ? offset + 1 : undefined,
                    background: amount === 0 ? 'var(--field)' :
                      'color-mix(in srgb, var(' + (amount < 0 ? '--chart-2' : '--chart-1') + ') ' +
                      (14 + 43 * Math.abs(amount) / peak) + '%, var(--surface))',
                  }}
                  onFocus={() => setDay(i + 1)} onPointerEnter={() => setDay(i + 1)} onClick={() => setDay(i + 1)}>
                  {i + 1}
                </button>
              ))}
            </div>
          ) : (
            <>
              <div className="pace-legend"><span>{month} to date</span><span>{last}</span></div>
              <div className="pace-plot">
                <div className="pace-axis" aria-hidden="true">
                  {[ceiling, (floor + ceiling) / 2, floor].map((v, i) => <span key={i}>{fromEur(v).replace(/\.00$/, '')}</span>)}
                </div>
                <div className="pace-drawing" onPointerMove={event => {
                  const rect = event.currentTarget.getBoundingClientRect();
                  setDay(Math.max(1, Math.min(count, Math.round((event.clientX - rect.left) / rect.width * (count - 1)) + 1)));
                }} onPointerLeave={event => { if (event.pointerType === 'mouse') setDay(null); }}>
                  <svg aria-hidden="true" viewBox="0 0 100 100" preserveAspectRatio="none">
                    <defs><linearGradient id={gradient} x2="0%" y2="100%">
                      <stop stopColor="var(--chart-1)" stopOpacity="0.28" />
                      <stop offset="100%" stopColor="var(--chart-1)" stopOpacity="0.015" />
                    </linearGradient></defs>
                    {[0, 50, 100].map(v => <line key={v} x2="100" y1={v} y2={v} stroke="var(--border)" vectorEffect="non-scaling-stroke" strokeDasharray="4 4" />)}
                    {floor < 0 && <line x2="100" y1={y(0)} y2={y(0)} stroke="var(--muted)" vectorEffect="non-scaling-stroke" />}
                    <polygon points={`0,${y(0)} ${points(current)} ${x(current.length - 1)},${y(0)}`} fill={`url(#${gradient})`} />
                    <polyline points={points(previous)} stroke="var(--chart-2)" strokeDasharray="5 5" />
                    <polyline points={points(current)} stroke="var(--chart-1)" />
                  </svg>
                  {ticks.map(i => <span className="pace-tick" key={i} style={{ left: x(i) + '%' }}>{i + 1}</span>)}
                  <i className="pace-cursor" style={{ left: x(index) + '%' }} />
                  {[previous, current].map((series, i) => index < series.length &&
                    <i key={i} className="pace-point" style={{ left: x(index) + '%', top: y(series[index]) + '%', background: i ? 'var(--chart-1)' : 'var(--chart-2)' }} />)}
                  <input type="range" aria-label="Inspect spending by day" min={1} max={count} value={index + 1}
                    aria-valuetext={readout} onChange={event => setDay(Number(event.target.value))} />
                </div>
              </div>
            </>
          )}
          <p className="pace-readout" aria-live={calendar ? 'polite' : 'off'}>{readout}</p>
        </>
      )}
    </>
  );
}

export function SpendingPace({ client }: { client: ApiClient }) {
  const [data, setData] = useState<DailySpending | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    client.dailySpending().then(result => { if (active) setData(result); })
      .catch(reason => { if (active) setError(reason instanceof Error ? reason.message : 'Could not load daily spending.'); });
    return () => { active = false; };
  }, [client]);
  return (
    <section className="panel spending-pace" aria-label="Daily spending">
      {error ? <ErrorState message={error} /> : data ? <PacePlot data={data} /> : <LoadingState message="Loading daily spending…" />}
    </section>
  );
}
