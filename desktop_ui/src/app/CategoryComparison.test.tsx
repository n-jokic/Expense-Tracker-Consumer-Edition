import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { InsightsOverview } from '../api/client';
import { CategoryComparison } from './CategoryComparison';
import { setDisplayCurrency } from './money';

type Category = InsightsOverview['categories'][number];

function category(name: string, current: number, previous: number): Category {
  return {
    category: name,
    current_eur: current,
    previous_eur: previous,
    change_pct: previous === 0 ? (current > 0 ? 100 : 0) : ((current - previous) / previous) * 100,
    direction: current > previous ? 'up' : current < previous ? 'down' : 'same',
  };
}

afterEach(() => {
  cleanup();
  setDisplayCurrency('EUR', {});
});

describe('CategoryComparison', () => {
  it('ranks spending, compares the same categories on a signed zero baseline, and keeps the full table available', () => {
    setDisplayCurrency('USD', { USD: 1.2 });
    const longName = 'Family activities and extracurricular supplies for the winter season';
    render(<CategoryComparison categories={[
      category('Food', 175, 120), category('Rent', 640, 640), category('Transport', 70, 160),
      category('Books', 100, 0), category('Clothes', 20, 80), category(longName, 15, 2), category('Older', 0, 0),
    ]} />);

    expect(screen.getByRole('button', { name: 'Spending', pressed: true })).toBeInTheDocument();
    const spendingList = within(screen.getByRole('list', { name: 'Categories ranked by spending this month' }));
    const spendingRows = spendingList.getAllByRole('listitem');
    expect(spendingRows).toHaveLength(4);
    expect(spendingRows[0]).toHaveTextContent('RentThis month: $768.00Last month: $768.00');
    expect(spendingRows[1]).toHaveTextContent('Food');
    expect(spendingRows[2]).toHaveTextContent('BooksThis month: $120.00Last month: $0.00');
    expect(spendingRows[3]).toHaveTextContent('Transport');
    expect(screen.getByText(/changed the most/).parentElement).toHaveTextContent('Books changed the most, with spending up $120.00.');

    fireEvent.click(screen.getByRole('button', { name: 'Change' }));
    expect(screen.getByRole('button', { name: 'Change', pressed: true })).toBeInTheDocument();
    const changeList = within(screen.getByRole('list', { name: 'Categories ranked by largest spending change' }));
    const changeRows = changeList.getAllByRole('listitem');
    expect(changeRows).toHaveLength(4);
    expect(changeRows[0]).toHaveTextContent('BooksChange: +$120.00');
    expect(changeRows[0].querySelector('[data-kind="increase"]')).toHaveStyle({ insetInlineStart: '50%', width: '50%' });
    expect(changeRows[1]).toHaveTextContent('TransportChange: -$108.00');
    expect(changeRows[1].querySelector('[data-kind="decrease"]')).toHaveStyle({ insetInlineStart: '5%', width: '45%' });
    expect(changeRows[2]).toHaveTextContent('Clothes');
    expect(changeRows[3]).toHaveTextContent('Food');

    const summary = screen.getByText('View all 7 categories');
    expect(summary.closest('details')).not.toHaveAttribute('open');
    fireEvent.click(summary);
    expect(summary.closest('details')).toHaveAttribute('open');
    const table = within(screen.getByRole('table', { name: 'Categories by month' }));
    expect(table.getAllByRole('row')).toHaveLength(8);
    expect(table.getByRole('rowheader', { name: longName })).toBeInTheDocument();
    expect(table.getByRole('row', { name: /Books/ })).toHaveTextContent('No prior spend');
    expect(table.getByRole('row', { name: /Older/ })).toHaveTextContent('$0.00$0.00No spend');
  });

  it('keeps missing amounts distinct from zero and skips those categories when ranking changes', () => {
    const missing = { ...category('Home', 0, 12), current_eur: null as unknown as number };
    render(<CategoryComparison categories={[missing]} />);
    expect(screen.getByRole('listitem')).toHaveTextContent('HomeThis month: —UnavailableLast month: €12.00');
    fireEvent.click(screen.getByRole('button', { name: 'Change' }));
    expect(screen.queryByRole('list')).not.toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'No categories have amounts for both months.' })).toBeInTheDocument();
    fireEvent.click(screen.getByText('View all 1 category'));
    expect(screen.getByRole('row', { name: /Home/ })).toHaveTextContent('HomeUnavailable€12.00Unavailable');
  });

  it('handles empty and no-change comparisons and preserves the detail table for historical categories', () => {
    const { rerender } = render(<CategoryComparison categories={[]} />);
    expect(screen.getByRole('status', { name: 'No category spending in either month.' })).toBeInTheDocument();
    expect(screen.queryByText(/View all/)).not.toBeInTheDocument();
    rerender(<CategoryComparison categories={[category('Older', 0, 0)]} />);
    expect(screen.queryByRole('list')).not.toBeInTheDocument();
    expect(screen.getByText('View all 1 category')).toBeInTheDocument();
    rerender(<CategoryComparison categories={[category('Rent', 400, 400)]} />);
    expect(screen.getByText('Category spending was steady where both months have data.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Change' }));
    expect(screen.getByRole('listitem')).toHaveTextContent('RentChange: €0.00');
  });
});
