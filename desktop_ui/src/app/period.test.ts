import { expect, it } from 'vitest';
import { coveredDates } from './period';

it.each([
  ['2026-12-01', '2027-01-01', '1 Dec 2026 – 31 Dec 2026'],
  ['2026-01-01', '2027-01-01', '1 Jan 2026 – 31 Dec 2026'],
  ['2028-02-01', '2028-03-01', '1 Feb 2028 – 29 Feb 2028'],
  ['2027-02-01', '2027-03-01', '1 Feb 2027 – 28 Feb 2027'],
  ['2026-03-05', '2026-03-29', '5 Mar 2026 – 28 Mar 2026'],
  ['2028-02-29', '2028-03-01', '29 Feb 2028'],
])('the period from %s to before %s is %s', (start, end_exclusive, text) => {
  expect(coveredDates({ start, end_exclusive })).toBe(text);
});
