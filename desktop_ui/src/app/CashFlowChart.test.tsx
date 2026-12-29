import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiClient, HomeChartsResponse } from '../api/client';
import { CashFlowChart } from './CashFlowChart';
import { setDisplayCurrency } from './money';

vi.mock('./planActions', () => ({ todayIso: () => '2026-02-15' }));

afterEach(() => {
  cleanup();
  setDisplayCurrency('EUR', {});
});

const data = {
  monthly_trend: [
    { month: '2025-09', income_eur: 2700, expenses_eur: 1500, savings_eur: 500 },
    { month: '2025-10', income_eur: 800, expenses_eur: 1000, savings_eur: 0 },
    { month: '2025-11', income_eur: 0, expenses_eur: 0, savings_eur: 0 },
    { month: '2025-12', income_eur: 900, expenses_eur: 200, savings_eur: 0 },
    { month: '2026-01', income_eur: 2700, expenses_eur: 1900, savings_eur: 0 },
    { month: '2026-02', income_eur: 1300, expenses_eur: -50, savings_eur: 0 },
  ],
} satisfies Pick<HomeChartsResponse, 'monthly_trend'>;

function clientWith(homeCharts: ReturnType<typeof vi.fn>): ApiClient {
  return { homeCharts } as unknown as ApiClient;
}

describe('CashFlowChart', () => {
  it('uses the rolling six months and shows actual amounts in the display currency', async () => {
    setDisplayCurrency('USD', { USD: 1.5 });
    const homeCharts = vi.fn().mockResolvedValue(data);
    const { container } = render(<CashFlowChart client={clientWith(homeCharts)} version={0} />);
    expect(homeCharts).toHaveBeenCalledWith('2025-09-01..2026-02-15');

    const october = await screen.findByRole('button', { name: 'October 2025. Income $1,200.00. Spending $1,500.00. Net -$300.00.' });
    const september = screen.getByRole('button', { name: /September 2025.*Net \$1,800.00/ });
    const november = screen.getByRole('button', { name: 'November 2025. Income $0.00. Spending $0.00. Net $0.00.' });
    const graph = screen.getByRole('group', { name: 'Monthly cash flow' });
    expect(within(graph).getAllByRole('button')).toHaveLength(6);
    expect(november.querySelector('.cash-flow-chart__bar')).toBeNull();
    expect(container.querySelector('.cash-flow-chart__bar[data-negative="true"]')).toBeInTheDocument();
    expect(container.querySelector('.cash-flow-chart__axis')).toHaveTextContent('$');

    fireEvent.pointerEnter(october);
    expect(container.querySelector('.cash-flow-chart__tooltip')).toHaveTextContent('-$300.00');
    act(() => september.focus());
    fireEvent.keyDown(september, { key: 'ArrowRight' });
    expect(october).toHaveFocus();
    expect(container.querySelector('.cash-flow-chart__tooltip')).toHaveTextContent('October 2025');
    fireEvent.keyDown(october, { key: 'Escape' });
    expect(container.querySelector('.cash-flow-chart__tooltip')).toBeNull();
    fireEvent.click(november);
    expect(container.querySelector('.cash-flow-chart__tooltip')).toHaveTextContent('Net$0.00');

    fireEvent.click(screen.getByRole('button', { name: 'Line chart' }));
    expect(screen.getByRole('button', { name: 'Line chart' })).toHaveAttribute('aria-pressed', 'true');
    expect(container.querySelectorAll('.cash-flow-chart__lines polyline')).toHaveLength(2);
    expect(october).toBeInTheDocument();
    expect(homeCharts).toHaveBeenCalledTimes(1);
  });

  it('loads twelve months through today and ignores an older response', async () => {
    let resolveSix: (response: typeof data) => void = () => undefined;
    const sixMonths = new Promise<typeof data>((resolve) => { resolveSix = resolve; });
    const twelveMonths = {
      monthly_trend: [
        ...Array.from({ length: 6 }, (_, month) => ({ month: `2025-0${month + 3}`, income_eur: 100, expenses_eur: 50, savings_eur: 0 })),
        ...data.monthly_trend,
      ],
    };
    const homeCharts = vi.fn().mockReturnValueOnce(sixMonths).mockResolvedValueOnce(twelveMonths);
    render(<CashFlowChart client={clientWith(homeCharts)} version={0} />);
    fireEvent.change(screen.getByRole('combobox', { name: 'Cash flow range' }), { target: { value: '12' } });
    expect(homeCharts).toHaveBeenLastCalledWith('2025-03-01..2026-02-15');
    expect(await screen.findByRole('button', { name: /^March 2025/ })).toBeInTheDocument();
    await act(async () => { resolveSix(data); });
    expect(within(screen.getByRole('group', { name: 'Monthly cash flow' })).getAllByRole('button')).toHaveLength(12);
  });

  it('recovers from a failed request and renders an all-zero series without artificial bars', async () => {
    const monthly_trend = data.monthly_trend.map((row) => ({ ...row, income_eur: 0, expenses_eur: 0 }));
    const client = clientWith(vi.fn().mockRejectedValueOnce(new Error('Cash flow is unavailable.')).mockResolvedValue({ monthly_trend }));
    const { container, rerender } = render(<CashFlowChart client={client} version={0} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Cash flow is unavailable.');
    rerender(<CashFlowChart client={client} version={1} />);
    expect(await screen.findByText('No income or spending in this range.')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(container.querySelector('.cash-flow-chart__bar')).toBeNull();
    expect(within(screen.getByRole('group', { name: 'Monthly cash flow' })).getAllByRole('button')).toHaveLength(6);
  });
});
