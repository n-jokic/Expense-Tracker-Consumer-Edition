import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import {
  BarChart, DonutChart, GroupedBarsChart, LineChart, Sparkline,
  CHART_TONE_COLORS,
} from './charts';

afterEach(cleanup);

describe('Sparkline', () => {
  it('renders an accessible polyline scaled to the given points', () => {
    const { container } = render(
      <Sparkline points={[10, 30, 20]} color="#067647" ariaLabel="Income daily trend" />,
    );
    expect(screen.getByRole('img', { name: 'Income daily trend' })).toBeInTheDocument();
    const polyline = container.querySelector('polyline');
    expect(polyline).not.toBeNull();
    expect(polyline).toHaveAttribute('stroke', '#067647');
    expect(polyline?.getAttribute('points')?.split(' ')).toHaveLength(3);
    expect(container.querySelector('circle')).toBeNull();
  });

  it('falls back to a single dot when there is exactly one point', () => {
    const { container } = render(
      <Sparkline points={[42]} ariaLabel="Expenses daily trend" />,
    );
    expect(container.querySelector('circle')).not.toBeNull();
    expect(container.querySelector('polyline')).toBeNull();
  });

  it('renders nothing without points so the parent can show an empty state', () => {
    const { container } = render(<Sparkline points={[]} ariaLabel="Empty trend" />);
    expect(container.firstChild).toBeNull();
  });
});

describe('LineChart', () => {
  it('renders one polyline per series with light axes, x labels and a legend', () => {
    const { container } = render(
      <LineChart
        ariaLabel="Monthly trend"
        xLabels={['2026-07', '2026-08', '2026-09']}
        series={[
          { label: 'Income', points: [100, 120, 90] },
          { label: 'Expenses', points: [40, 60, 30] },
        ]}
      />,
    );
    expect(screen.getByRole('img', { name: 'Monthly trend' })).toBeInTheDocument();
    expect(container.querySelectorAll('polyline')).toHaveLength(2);
    expect(container.querySelectorAll('text')).toHaveLength(3);
    expect(screen.getByText('2026-09')).toBeInTheDocument();
    expect(screen.getByText('Income')).toBeInTheDocument();
    expect(screen.getByText('Expenses')).toBeInTheDocument();
  });

  it('marks dashed series with a stroke-dasharray attribute', () => {
    const { container } = render(
      <LineChart
        ariaLabel="Cumulative net cash flow"
        xLabels={['2026-08', '2026-09']}
        series={[
          { label: 'Cumulative net', points: [60, 90], dashed: true },
          { label: 'Savings', points: [10, 20] },
        ]}
      />,
    );
    const polylines = container.querySelectorAll('polyline');
    expect(polylines[0]).toHaveAttribute('stroke-dasharray', '4 3');
    expect(polylines[1]).not.toHaveAttribute('stroke-dasharray');
  });

  it('handles a single point per series without a polyline', () => {
    const { container } = render(
      <LineChart ariaLabel="Single month" series={[{ label: 'Income', points: [5] }]} />,
    );
    expect(container.querySelector('circle')).not.toBeNull();
    expect(container.querySelector('polyline')).toBeNull();
  });

  it('renders nothing when every series is empty', () => {
    const { container } = render(
      <LineChart ariaLabel="Nothing" series={[{ label: 'Income', points: [] }]} />,
    );
    expect(container.firstChild).toBeNull();
  });
});

describe('BarChart', () => {
  it('renders one rect per bar with tone colors and labels', () => {
    const { container } = render(
      <BarChart
        ariaLabel="Savings rate by month"
        bars={[
          { label: '2026-07', value: 5 },
          { label: '2026-08', value: 12, tone: 'warn' },
          { label: '2026-09', value: 8 },
        ]}
        format={(value) => `${value.toFixed(2)}%`}
      />,
    );
    expect(screen.getByRole('img', { name: /Savings rate by month: 2026-07 5\.00%, 2026-08 12\.00%, 2026-09 8\.00%/ })).toBeInTheDocument();
    const rects = container.querySelectorAll('rect');
    expect(rects).toHaveLength(3);
    expect(rects[1]).toHaveAttribute('fill', CHART_TONE_COLORS.warn);
    expect(screen.getByText('2026-08')).toBeInTheDocument();
  });

  it('renders dashed target lines with their legend labels', () => {
    const { container } = render(
      <BarChart
        ariaLabel="Savings rate by month"
        bars={[{ label: '2026-09', value: 9 }]}
        targetLines={[
          { value: 10, label: 'Target 10%' },
          { value: 20, label: 'Goal 20%' },
        ]}
      />,
    );
    const targets = container.querySelectorAll('line[stroke-dasharray]');
    expect(targets).toHaveLength(2);
    expect(screen.getByText('Target 10%')).toBeInTheDocument();
    expect(screen.getByText('Goal 20%')).toBeInTheDocument();
  });

  it('renders nothing without bars', () => {
    const { container } = render(<BarChart ariaLabel="Nothing" bars={[]} />);
    expect(container.firstChild).toBeNull();
  });

  it('draws negative bars below the zero baseline and carries values in the aria-label', () => {
    const { container } = render(
      <BarChart
        ariaLabel="Savings rate by month"
        bars={[
          { label: '2026-08', value: 6 },
          { label: '2026-09', value: -2.5 },
          { label: '2026-10', value: 0 },
        ]}
      />,
    );
    expect(screen.getByRole('img', { name: /Savings rate by month/ }))
      .toHaveAttribute('aria-label', expect.stringContaining('-€2.50'));
    const rects = container.querySelectorAll('rect');
    expect(rects).toHaveLength(3);
    const positiveY = Number(rects[0].getAttribute('y'));
    const negativeY = Number(rects[1].getAttribute('y'));
    const zeroBarY = Number(rects[2].getAttribute('y'));
    // The negative bar hangs below the baseline instead of collapsing to 0.
    expect(Number(rects[1].getAttribute('height'))).toBeGreaterThan(0);
    expect(negativeY).toBe(zeroBarY);
    expect(negativeY).toBeGreaterThan(positiveY);
    // A 0% bar stays a zero-height sliver at the baseline — visually distinct.
    expect(Number(rects[2].getAttribute('height'))).toBe(0);
    // The baseline axis itself sits on the zero line.
    const axis = container.querySelector('line:not([stroke-dasharray])');
    expect(Number(axis?.getAttribute('y1'))).toBe(zeroBarY);
  });

  it('positions target lines correctly when the domain includes negatives', () => {
    const { container } = render(
      <BarChart
        ariaLabel="Savings rate by month"
        bars={[{ label: '2026-08', value: -2 }, { label: '2026-09', value: 4 }]}
        targetLines={[{ value: 10, label: 'Target 10%' }]}
      />,
    );
    const target = container.querySelector('line[stroke-dasharray]');
    const axis = container.querySelector('line:not([stroke-dasharray])');
    expect(target).not.toBeNull();
    // The 10% target is the domain max, so it must sit above the zero axis.
    expect(Number(target?.getAttribute('y1'))).toBeLessThan(Number(axis?.getAttribute('y1')));
  });
});

describe('DonutChart', () => {
  it('renders one arc per slice plus a value legend', () => {
    const { container } = render(
      <DonutChart
        ariaLabel="Spending by category: Groceries €25.00; Other €75.00"
        slices={[
          { label: 'Groceries', value: 25 },
          { label: 'Other', value: 75 },
        ]}
      />,
    );
    expect(screen.getByRole('img', { name: 'Spending by category: Groceries €25.00; Other €75.00' }))
      .toBeInTheDocument();
    expect(container.querySelectorAll('circle[stroke-dasharray]')).toHaveLength(2);
    expect(screen.getByText('Groceries €25.00')).toBeInTheDocument();
    expect(screen.getByText('Other €75.00')).toBeInTheDocument();
  });

  it('renders nothing for empty or zero-total slices', () => {
    const { container } = render(
      <DonutChart ariaLabel="Nothing" slices={[{ label: 'Groceries', value: 0 }]} />,
    );
    expect(container.firstChild).toBeNull();
    const rerender = render(<DonutChart ariaLabel="Empty" slices={[]} />);
    expect(rerender.container.firstChild).toBeNull();
  });
});

describe('GroupedBarsChart', () => {
  it('renders a ghost budget bar and a toned actual bar per category', () => {
    const { container } = render(
      <GroupedBarsChart
        ariaLabel="Budget vs actual"
        groups={[
          {
            label: 'Groceries',
            bars: [{ value: 100, ghost: true }, { value: 120, tone: 'negative' }],
          },
          {
            label: 'Other',
            bars: [{ value: 50, ghost: true }, { value: 20, tone: 'positive' }],
          },
        ]}
      />,
    );
    expect(screen.getByRole('img', { name: 'Budget vs actual' })).toBeInTheDocument();
    const rects = container.querySelectorAll('rect');
    expect(rects).toHaveLength(4);
    expect(rects[0]).toHaveAttribute('fill', 'none');
    expect(rects[0]).toHaveAttribute('stroke-dasharray', '3 3');
    expect(rects[1]).toHaveAttribute('fill', CHART_TONE_COLORS.negative);
    expect(rects[3]).toHaveAttribute('fill', CHART_TONE_COLORS.positive);
    expect(screen.getByText('Groceries')).toBeInTheDocument();
    expect(screen.getByText('Actual')).toBeInTheDocument();
  });

  it('renders nothing without groups', () => {
    const { container } = render(<GroupedBarsChart ariaLabel="Nothing" groups={[]} />);
    expect(container.firstChild).toBeNull();
  });
});
