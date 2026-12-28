import { fromEur } from '../app/money';
// Hand-rolled, dependency-free SVG chart primitives (Wave 5B-2).
// Purely presentational: no fetching, no state, no external chart library —
// the project is deliberately dependency-light. Every component is
// keyboard/screen-reader accessible via role="img" + a data-summarizing
// aria-label, renders null on empty input (the parent shows an EmptyState)
// and degrades gracefully for one- or two-point datasets.

/** Deterministic categorical palette; charts pick by index, never at random. */
export const CHART_PALETTE = [
  '#0f5c5c', '#175cd3', '#b54708', '#6941c6', '#067647', '#b42318', '#dd2590',
] as const;

export type ChartTone = 'positive' | 'negative' | 'warn' | 'neutral';

export const CHART_TONE_COLORS: Record<ChartTone, string> = {
  positive: '#067647',
  negative: '#b42318',
  warn: '#b54708',
  neutral: '#0f5c5c',
};

/** Scale helper: maps a value onto the padded pixel box, keeping 0 in view. */
function makeScaler(min: number, max: number, from: number, to: number) {
  const span = max - min || 1;
  return (value: number) => to - ((value - min) / span) * (to - from);
}

function Legend({ items }: { items: Array<{ label: string; color?: string; swatch?: 'outline' }> }) {
  return (
    <figcaption className="chart-caption">
      {items.map((item) => (
        <span key={item.label}>
          {item.swatch === 'outline'
            ? <i className="chart-swatch chart-swatch-outline" aria-hidden="true" />
            : <i className="chart-swatch" style={{ background: item.color }} aria-hidden="true" />}
          {item.label}
        </span>
      ))}
    </figcaption>
  );
}

function truncate(label: string, max = 10): string {
  return label.length <= max ? label : `${label.slice(0, max - 1)}…`;
}

export function Sparkline({ points, color = CHART_PALETTE[0], ariaLabel }: {
  points: number[];
  color?: string;
  ariaLabel: string;
}) {
  if (points.length === 0) return null;
  const width = 120;
  const height = 32;
  const pad = 3;
  const min = Math.min(...points, 0);
  const max = Math.max(...points, 0);
  const yFor = makeScaler(min, max, pad, height - pad);
  if (points.length === 1) {
    return (
      <svg role="img" aria-label={ariaLabel} viewBox={`0 0 ${width} ${height}`} className="chart-sparkline" focusable="false">
        <circle cx={width / 2} cy={yFor(points[0])} r={2.5} fill={color} />
      </svg>
    );
  }
  const coords = points.map((value, index) => {
    const x = pad + (index * (width - pad * 2)) / (points.length - 1);
    return `${x.toFixed(2)},${yFor(value).toFixed(2)}`;
  });
  return (
    <svg role="img" aria-label={ariaLabel} viewBox={`0 0 ${width} ${height}`} className="chart-sparkline" focusable="false">
      <polyline
        points={coords.join(' ')}
        fill="none"
        stroke={color}
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function LineChart({ series, xLabels, ariaLabel }: {
  series: Array<{ label: string; points: number[]; color?: string; dashed?: boolean }>;
  xLabels?: string[];
  ariaLabel: string;
}) {
  const usable = series.filter((line) => line.points.length > 0);
  if (usable.length === 0) return null;
  const width = 320;
  const height = 150;
  const padL = 8;
  const padR = 8;
  const padT = 8;
  const padB = 22;
  const values = usable.flatMap((line) => line.points);
  const yFor = makeScaler(Math.min(...values, 0), Math.max(...values, 0), padT, height - padB);
  const xFor = (index: number, count: number): number => (
    count === 1 ? (padL + (width - padL - padR) / 2) : padL + (index * (width - padL - padR)) / (count - 1)
  );
  const zeroY = yFor(0).toFixed(2);
  const labelStep = Math.max(1, Math.ceil((xLabels?.length ?? 0) / 6));
  return (
    <figure className="chart-figure">
      <svg role="img" aria-label={ariaLabel} viewBox={`0 0 ${width} ${height}`} focusable="false">
        <line className="chart-axis" x1={padL} y1={padT} x2={padL} y2={height - padB} />
        <line className="chart-axis" x1={padL} y1={zeroY} x2={width - padR} y2={zeroY} />
        {usable.map((line, lineIndex) => {
          const color = line.color ?? CHART_PALETTE[lineIndex % CHART_PALETTE.length];
          if (line.points.length === 1) {
            return <circle key={line.label} cx={xFor(0, 1)} cy={yFor(line.points[0])} r={3} fill={color} />;
          }
          return (
            <polyline
              key={line.label}
              points={line.points.map((value, index) => `${xFor(index, line.points.length).toFixed(2)},${yFor(value).toFixed(2)}`).join(' ')}
              fill="none"
              stroke={color}
              strokeWidth={2}
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeDasharray={line.dashed ? '4 3' : undefined}
            />
          );
        })}
        {xLabels?.map((label, index) => ({ label, index }))
          .filter(({ index }) => index % labelStep === 0 || index === xLabels.length - 1)
          .map(({ label, index }) => (
            // Labels sit at their data point positions, thinned to stay legible.
            <text
              key={`${label}-${index}`}
              className="chart-label"
              x={xFor(index, xLabels.length).toFixed(2)}
              y={height - 8}
              textAnchor={xLabels.length === 1 ? 'middle' : index === 0 ? 'start' : index === xLabels.length - 1 ? 'end' : 'middle'}
            >
              {truncate(label)}
            </text>
          ))}
      </svg>
      <Legend items={usable.map((line, lineIndex) => ({ label: line.label, color: line.color ?? CHART_PALETTE[lineIndex % CHART_PALETTE.length] }))} />
    </figure>
  );
}

/** Lines on a real time axis: series can have different dates and lengths. */
export function DateLineChart({ series, ariaLabel, format = fromEur }: {
  series: Array<{ label: string; points: Array<{ date: string; value: number }> }>;
  ariaLabel: string;
  format?: (value: number) => string;
}) {
  const usable = series
    .map((line, index) => ({ ...line, color: CHART_PALETTE[index % CHART_PALETTE.length] }))
    .filter((line) => line.points.length > 0);
  if (usable.length === 0) return null;
  const width = 320;
  const height = 150;
  const pad = 8;
  const padB = 22;
  const all = usable.flatMap((line) => line.points);
  const values = all.map((point) => point.value);
  const top = Math.max(...values, 0);
  const yFor = makeScaler(Math.min(...values, 0), top, 18, height - padB);
  const times = all.map((point) => Date.parse(point.date));
  const start = Math.min(...times);
  const end = Math.max(...times);
  const xFor = (date: string) => (end === start ? width / 2
    : pad + ((Date.parse(date) - start) / (end - start)) * (width - pad * 2));
  const dates = all.map((point) => point.date).sort();
  const summary = usable.map((line) => {
    const last = line.points[line.points.length - 1];
    return `${line.label} ${format(last.value)} on ${last.date}`;
  }).join('; ');
  return (
    <figure className="chart-figure">
      <svg role="img" aria-label={`${ariaLabel}: ${summary}`} viewBox={`0 0 ${width} ${height}`} focusable="false">
        <line className="chart-axis" x1={pad} y1={yFor(0).toFixed(2)} x2={width - pad} y2={yFor(0).toFixed(2)} />
        <text className="chart-label" x={pad} y={10}>{format(top)}</text>
        {usable.map((line) => (
          <g key={line.label}>
            <polyline
              points={line.points.map((point) => `${xFor(point.date).toFixed(2)},${yFor(point.value).toFixed(2)}`).join(' ')}
              fill="none" stroke={line.color} strokeWidth={2} strokeLinecap="round" strokeLinejoin="round"
            />
            {line.points.map((point, pointIndex) => (
              <circle key={`${point.date}-${pointIndex}`} cx={xFor(point.date).toFixed(2)} cy={yFor(point.value).toFixed(2)} r={2} fill={line.color}>
                <title>{`${line.label}, ${point.date}: ${format(point.value)}`}</title>
              </circle>
            ))}
          </g>
        ))}
        <text className="chart-label" x={pad} y={height - 8}>{dates[0]}</text>
        {end > start && <text className="chart-label" x={width - pad} y={height - 8} textAnchor="end">{dates[dates.length - 1]}</text>}
      </svg>
      <Legend items={usable} />
    </figure>
  );
}

export function BarChart({ bars, targetLines, ariaLabel, format = fromEur }: {
  bars: Array<{ label: string; value: number; tone?: ChartTone }>;
  targetLines?: Array<{ value: number; label: string }>;
  ariaLabel: string;
  format?: (value: number) => string;
}) {
  if (bars.length === 0) return null;
  const width = 320;
  const height = 150;
  const padL = 8;
  const padR = 8;
  const padT = 8;
  const padB = 22;
  // Zero-inclusive domain (mirrors LineChart): negative bars draw DOWNWARD
  // from the zero baseline instead of collapsing into a 0-height sliver that
  // is indistinguishable from a 0% month.
  const values = [...bars.map((bar) => bar.value), ...(targetLines ?? []).map((line) => line.value)];
  const yFor = makeScaler(Math.min(...values, 0), Math.max(...values, 0), padT, height - padB);
  const zeroY = yFor(0);
  const slot = (width - padL - padR) / bars.length;
  const barWidth = Math.min(slot * 0.6, 48);
  // The text channel must carry the data: every bar's label + value is appended.
  const fullAriaLabel = `${ariaLabel}: ${bars.map((bar) => `${bar.label} ${format(bar.value)}`).join(', ')}`;
  return (
    <figure className="chart-figure">
      <svg role="img" aria-label={fullAriaLabel} viewBox={`0 0 ${width} ${height}`} focusable="false">
        <line className="chart-axis" x1={padL} y1={zeroY.toFixed(2)} x2={width - padR} y2={zeroY.toFixed(2)} />
        {bars.map((bar, index) => {
          const barY = yFor(bar.value);
          const x = padL + index * slot + (slot - barWidth) / 2;
          return (
            <g key={`${bar.label}-${index}`}>
              <rect x={x.toFixed(2)} y={Math.min(barY, zeroY).toFixed(2)} width={barWidth.toFixed(2)} height={Math.abs(zeroY - barY).toFixed(2)} rx={2} fill={CHART_TONE_COLORS[bar.tone ?? 'neutral']}>
                <title>{`${bar.label}: ${format(bar.value)}`}</title>
              </rect>
              <text className="chart-label" x={(x + barWidth / 2).toFixed(2)} y={height - 8} textAnchor="middle">{truncate(bar.label)}</text>
            </g>
          );
        })}
        {targetLines?.map((line) => (
          <line
            key={line.label}
            className="chart-target"
            x1={padL}
            y1={yFor(line.value).toFixed(2)}
            x2={width - padR}
            y2={yFor(line.value).toFixed(2)}
            stroke={CHART_TONE_COLORS.warn}
            strokeDasharray="4 3"
          />
        ))}
      </svg>
      {targetLines && targetLines.length > 0 && <Legend items={targetLines.map((line) => ({ label: line.label, color: CHART_TONE_COLORS.warn }))} />}
    </figure>
  );
}

export function DonutChart({ slices, ariaLabel }: {
  slices: Array<{ label: string; value: number }>;
  ariaLabel: string;
}) {
  const total = slices.reduce((sum, slice) => sum + Math.max(slice.value, 0), 0);
  if (slices.length === 0 || total <= 0) return null;
  const size = 160;
  const radius = 60;
  const circumference = 2 * Math.PI * radius;
  let accumulated = 0;
  return (
    <figure className="chart-figure chart-donut">
      <svg role="img" aria-label={ariaLabel} viewBox={`0 0 ${size} ${size}`} focusable="false">
        <g transform={`rotate(-90 ${size / 2} ${size / 2})`}>
          {slices.filter((slice) => slice.value > 0).map((slice, index) => {
            const fraction = slice.value / total;
            const dash = (fraction * circumference).toFixed(2);
            const element = (
              <circle
                key={slice.label}
                cx={size / 2}
                cy={size / 2}
                r={radius}
                fill="none"
                stroke={CHART_PALETTE[index % CHART_PALETTE.length]}
                strokeWidth={22}
                strokeDasharray={`${dash} ${(circumference - Number(dash)).toFixed(2)}`}
                strokeDashoffset={(-accumulated * circumference).toFixed(2)}
              >
                <title>{`${slice.label}: ${fromEur(slice.value)}`}</title>
              </circle>
            );
            accumulated += fraction;
            return element;
          })}
        </g>
      </svg>
      <Legend items={slices.map((slice, index) => ({ label: `${slice.label} ${fromEur(slice.value)}`, color: CHART_PALETTE[index % CHART_PALETTE.length] }))} />
    </figure>
  );
}

export function GroupedBarsChart({ groups, ariaLabel }: {
  groups: Array<{ label: string; bars: Array<{ value: number; tone?: ChartTone; ghost?: boolean }> }>;
  ariaLabel: string;
}) {
  if (groups.length === 0) return null;
  const width = 320;
  const height = 150;
  const padL = 8;
  const padR = 8;
  const padT = 8;
  const padB = 22;
  const max = Math.max(...groups.flatMap((group) => group.bars.map((bar) => bar.value)), 0);
  const yFor = makeScaler(0, max, padT, height - padB);
  const slot = (width - padL - padR) / groups.length;
  const barWidth = Math.min((slot * 0.7) / Math.max(groups[0].bars.length, 1), 28);
  return (
    <figure className="chart-figure">
      <svg role="img" aria-label={ariaLabel} viewBox={`0 0 ${width} ${height}`} focusable="false">
        <line className="chart-axis" x1={padL} y1={height - padB} x2={width - padR} y2={height - padB} />
        {groups.map((group, groupIndex) => {
          const groupX = padL + groupIndex * slot;
          const innerSlot = slot / Math.max(group.bars.length, 1);
          return (
            <g key={group.label}>
              {group.bars.map((bar, barIndex) => {
                const barHeight = Math.max(yFor(0) - yFor(bar.value), 0);
                const x = groupX + barIndex * innerSlot + (innerSlot - barWidth) / 2;
                return bar.ghost ? (
                  <rect
                    key={`${group.label}-ghost-${barIndex}`}
                    x={x.toFixed(2)}
                    y={(height - padB - barHeight).toFixed(2)}
                    width={barWidth.toFixed(2)}
                    height={barHeight.toFixed(2)}
                    rx={2}
                    fill="none"
                    stroke={CHART_TONE_COLORS.neutral}
                    strokeDasharray="3 3"
                  >
                    <title>{`${group.label} budget: ${fromEur(bar.value)}`}</title>
                  </rect>
                ) : (
                  <rect
                    key={`${group.label}-actual-${barIndex}`}
                    x={x.toFixed(2)}
                    y={(height - padB - barHeight).toFixed(2)}
                    width={barWidth.toFixed(2)}
                    height={barHeight.toFixed(2)}
                    rx={2}
                    fill={CHART_TONE_COLORS[bar.tone ?? 'neutral']}
                  >
                    <title>{`${group.label}: ${fromEur(bar.value)}`}</title>
                  </rect>
                );
              })}
              <text className="chart-label" x={(groupX + slot / 2).toFixed(2)} y={height - 8} textAnchor="middle">{truncate(group.label)}</text>
            </g>
          );
        })}
      </svg>
      <Legend items={[
        { label: 'Budget (outline)', swatch: 'outline' as const },
        { label: 'Actual' },
      ]} />
    </figure>
  );
}
