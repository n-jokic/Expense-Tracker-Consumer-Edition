import type { LucideIcon } from 'lucide-react';
import { Link } from 'react-router-dom';

export function Metric({ label, value, note, icon: Icon, to }: {
  label: string; value: string; note?: string | null; icon?: LucideIcon; to?: string;
}) {
  return (
    <section className="state-card">
      <p className="metric-label">{Icon && <Icon size={16} aria-hidden="true" />}{to ? <Link to={to}>{label}</Link> : label}</p>
      <strong className="kpi-value">{value}</strong>
      {note && <small className="muted">{note}</small>}
    </section>
  );
}
