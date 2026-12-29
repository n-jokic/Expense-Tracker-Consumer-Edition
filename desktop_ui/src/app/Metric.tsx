import type { LucideIcon } from 'lucide-react';

export function Metric({ label, value, note, icon: Icon }: {
  label: string; value: string; note?: string | null; icon?: LucideIcon;
}) {
  return (
    <section className="state-card">
      <p className="metric-label">{Icon && <Icon size={16} aria-hidden="true" />}{label}</p>
      <strong className="kpi-value">{value}</strong>
      {note && <small className="muted">{note}</small>}
    </section>
  );
}
