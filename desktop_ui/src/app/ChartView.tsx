import { EmptyState } from '../components/States';
import { BarChart, DonutChart, LineChart } from '../components/charts';

/** A chart from Ask, or the same chart saved on Home. */
export function ChartView({ title, type, rows }: {
  title: string;
  type: 'line' | 'bar' | 'pie';
  rows: Array<{ label: string; amount_eur: number }>;
}) {
  if (rows.length === 0) return <EmptyState message="No expenses for this chart in this period." />;
  const ariaLabel = `${title}: ${rows.map((row) => `${row.label} €${row.amount_eur.toFixed(2)}`).join('; ')}`;
  const bars = rows.map((row) => ({ label: row.label, value: row.amount_eur }));
  if (type === 'pie') return <DonutChart ariaLabel={ariaLabel} slices={bars} />;
  if (type === 'bar') return <BarChart ariaLabel={ariaLabel} bars={bars} />;
  return <LineChart ariaLabel={ariaLabel} xLabels={bars.map((bar) => bar.label)}
                    series={[{ label: 'Expenses', points: bars.map((bar) => bar.value) }]} />;
}
