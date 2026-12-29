function day(date: Date): string {
  return `${date.getUTCDate()} ${date.toLocaleString('en', { month: 'short', timeZone: 'UTC' })} ${date.getUTCFullYear()}`;
}

/** The first and the last day that a period covers. The API sends the day after
 * the last one (`end_exclusive`), which a reader would count as included. */
export function coveredDates(period: { start: string; end_exclusive: string }): string {
  const last = new Date(period.end_exclusive);
  last.setUTCDate(last.getUTCDate() - 1);
  const [from, through] = [day(new Date(period.start)), day(last)];
  return from === through ? from : `${from} – ${through}`;
}
