import { useState } from 'react';
import { todayIso } from './planActions';

type Kind = 'month' | 'quarter' | 'year' | 'custom';

/** Reports the period in the API grammar: YYYY-MM, YYYY-Qn, YYYY or
 * YYYY-MM-DD..YYYY-MM-DD. An incomplete or reversed input reports nothing. */
export function PeriodPicker({ onChange }: { onChange: (period: string) => void }) {
  const today = todayIso();
  const [kind, setKind] = useState<Kind>('month');
  const [month, setMonth] = useState(today.slice(0, 7));
  const [year, setYear] = useState(today.slice(0, 4));
  const [quarter, setQuarter] = useState(String(Math.ceil(Number(today.slice(5, 7)) / 3)));
  const [from, setFrom] = useState(`${today.slice(0, 7)}-01`);
  const [through, setThrough] = useState(today);

  function report(next: { kind?: Kind; month?: string; year?: string; quarter?: string; from?: string; through?: string }) {
    const value = { kind, month, year, quarter, from, through, ...next };
    if (value.kind === 'month') { if (/^\d{4}-\d{2}$/.test(value.month)) onChange(value.month); }
    else if (value.kind === 'custom') { if (value.from && value.through && value.from <= value.through) onChange(`${value.from}..${value.through}`); }
    else if (/^[12]\d{3}$/.test(value.year)) onChange(value.kind === 'year' ? value.year : `${value.year}-Q${value.quarter}`);
  }

  return (
    <div className="inline-form" role="group" aria-label="Period">
      <select aria-label="Period type" value={kind}
        onChange={(event) => { const next = event.target.value as Kind; setKind(next); report({ kind: next }); }}>
        <option value="month">Month</option>
        <option value="quarter">Quarter</option>
        <option value="year">Year</option>
        <option value="custom">Custom</option>
      </select>
      {kind === 'month' && <input type="month" aria-label="Month" value={month}
        onChange={(event) => { setMonth(event.target.value); report({ month: event.target.value }); }} />}
      {(kind === 'quarter' || kind === 'year') && <input type="number" aria-label="Year" min={1000} max={2999} value={year}
        onChange={(event) => { setYear(event.target.value); report({ year: event.target.value }); }} />}
      {kind === 'quarter' && <select aria-label="Quarter" value={quarter}
        onChange={(event) => { setQuarter(event.target.value); report({ quarter: event.target.value }); }}>
        {['1', '2', '3', '4'].map((value) => <option key={value} value={value}>Q{value}</option>)}
      </select>}
      {kind === 'custom' && <>
        <input type="date" aria-label="From" value={from}
          onChange={(event) => { setFrom(event.target.value); report({ from: event.target.value }); }} />
        <input type="date" aria-label="Through" value={through}
          onChange={(event) => { setThrough(event.target.value); report({ through: event.target.value }); }} />
        {from > through && <p role="alert">Through must be on or after From.</p>}
      </>}
    </div>
  );
}
