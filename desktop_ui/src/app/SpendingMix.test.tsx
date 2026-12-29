import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { SpendingMix } from './SpendingMix';

afterEach(cleanup);

describe('SpendingMix', () => {
  it('uses a ranked legend to preview and select shares', () => {
    render(<SpendingMix rows={[
      { category: 'Groceries', amount_eur: 25 },
      { category: 'Other', amount_eur: 75 },
    ]} />);

    expect(screen.getByRole('img', { name: 'Spending by category: Groceries €25.00; Other €75.00' })).toBeInTheDocument();
    expect(screen.getByText('€100.00')).toBeInTheDocument();
    const legend = within(screen.getByRole('list', { name: 'Category totals' }));
    const [other, groceries] = legend.getAllByRole('button');
    expect(other).toHaveAccessibleName('Other €75.00 75%');
    expect(groceries).toHaveAccessibleName('Groceries €25.00 25%');
    expect(screen.getByText('Groceries €25.00')).toBeVisible();

    fireEvent.focus(groceries);
    expect(screen.getAllByText('25%')).toHaveLength(2);
    fireEvent.click(groceries);
    fireEvent.blur(groceries);
    expect(groceries).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getAllByText('25%')).toHaveLength(2);

    fireEvent.pointerOver(other);
    expect(screen.getAllByText('75%')).toHaveLength(2);
    fireEvent.pointerOut(other);
    expect(screen.getAllByText('25%')).toHaveLength(2);
    fireEvent.click(groceries);
    expect(groceries).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByText('€100.00')).toBeInTheDocument();
  });

  it('calculates shares from positive totals and shows signed amounts in bars', () => {
    render(<SpendingMix rows={[
      { category: 'Groceries', amount_eur: 45 },
      { category: 'Adjustment', amount_eur: -12 },
      { category: 'Transport', amount_eur: 15 },
      { category: 'Other', amount_eur: 0 },
    ]} />);

    expect(screen.getByText('€60.00')).toBeInTheDocument();
    expect(screen.getByText('Net spending €48.00. Shares use positive category totals.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Groceries €45.00 75%' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Other €0.00 0%' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Adjustment -€12.00' })).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: 'Bar chart' }));
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(screen.getByText('€48.00')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Adjustment -€12.00' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Bar chart' })).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(screen.getByRole('button', { name: 'Donut chart' }));
    expect(screen.getByRole('img')).toBeInTheDocument();
  });

  it.each([0, -12])('shows a signed total of %s without inventing any shares', (amount) => {
    render(<SpendingMix rows={[{ category: 'Adjustment', amount_eur: amount }]} />);

    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Spending chart view' })).not.toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Category totals' })).toBeInTheDocument();
    expect(screen.queryByText('%', { exact: false })).not.toBeInTheDocument();
  });

  it('preserves the no-expenses state when there are no categories', () => {
    render(<SpendingMix rows={[]} />);

    expect(screen.getByRole('heading', { name: 'Spending by category' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'No expenses for this period.' })).toBeInTheDocument();
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });
});
