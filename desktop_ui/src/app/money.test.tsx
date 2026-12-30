import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { BarChart } from '../components/charts';
import { displayCurrency, fromEur, fromRecord, setDisplayCurrency } from './money';

afterEach(() => { cleanup(); setDisplayCurrency('EUR', {}); });

describe('display currency', () => {
  it('shows EUR by default', () => {
    expect(fromEur(1234.5)).toBe('€1,234.50');
    expect(fromEur(-5)).toBe('-€5.00');
    expect(fromEur(-0.001)).toBe('€0.00');
  });

  it('converts with the format of the legacy app', () => {
    setDisplayCurrency('RSD', { RSD: 117.2 });
    expect(fromEur(10)).toBe('1,172 din');
    setDisplayCurrency('USD', { USD: 1.1 });
    expect(fromEur(1000)).toBe('$1,100.00');
  });

  it('shows the typed amount of a record without converting it twice', () => {
    setDisplayCurrency('RSD', { RSD: 117.2 });
    expect(fromRecord(8.5, 1000, 'RSD')).toBe('1,000 din');
    expect(fromRecord(10, 10, 'EUR')).toBe('1,172 din (10.00 EUR)');
    expect(fromRecord(10, 11, 'USD')).toBe('1,172 din (11.00 USD)');
    expect(fromRecord(10, 1600, 'JPY')).toBe('1,172 din (1600.00 JPY, no rate)');
  });

  it.each([undefined, 0, Number.NaN])('falls back to EUR when the rate is %s', (rate) => {
    setDisplayCurrency('RSD', { RSD: rate as number });
    expect(displayCurrency()).toBe('EUR');
    expect(fromEur(10)).toBe('€10.00');
  });

  it('is used by charts, but not for percentages', () => {
    setDisplayCurrency('RSD', { RSD: 100 });
    render(<>
      <BarChart ariaLabel="Spending" bars={[{ label: 'May', value: 5 }]} />
      <BarChart ariaLabel="Rate" bars={[{ label: 'May', value: 5 }]} format={(value) => `${value}%`} />
    </>);
    expect(screen.getByRole('img', { name: 'Spending: May 500 din' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Rate: May 5%' })).toBeInTheDocument();
  });
});
