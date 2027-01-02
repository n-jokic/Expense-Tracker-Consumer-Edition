import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ApiClient, EmailCandidate } from '../api/client';
import { EmailCandidates } from './EmailCandidates';

afterEach(cleanup);

const lamp: EmailCandidate = {
  description: 'Desk lamp', amount: 24.9, currency: 'EUR', category: 'Home', subcategory: '', date: '2026-08-21',
  confidence: 0.85, other_amount: null, source_email: null, uid: null,
};
const saved = { changed: true, revision: 2, affected_ids: ['e1'], undo_token: 'undo-1', message: 'Expense added.' };

function open(overrides: Record<string, unknown>) {
  const client = { createExpense: vi.fn().mockResolvedValue(saved), markEmailsSeen: vi.fn().mockResolvedValue(undefined), ...overrides };
  const onBooked = vi.fn().mockResolvedValue(undefined);
  render(<EmailCandidates client={client as unknown as ApiClient} csrfToken="csrf" currencies={['EUR', 'USD']} onBooked={onBooked} />);
  return { client, onBooked };
}
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name, hidden: true }));

it('books a pasted item in the chosen currency, and asks before a duplicate', async () => {
  const createExpense = vi.fn()
    .mockRejectedValueOnce(Object.assign(new Error('Already booked.'), { status: 409, code: 'DUPLICATE_EXPENSE' }))
    .mockResolvedValueOnce(saved);
  const { client, onBooked } = open({ createExpense, parseEmail: vi.fn().mockResolvedValue({ candidates: [lamp] }) });
  fireEvent.change(screen.getByLabelText('Email text'), { target: { value: 'an order' } });
  click('Find items');
  fireEvent.change(await screen.findByLabelText('Currency of Desk lamp'), { target: { value: 'USD' } });
  expect(createExpense).not.toHaveBeenCalled();
  click('Book Desk lamp');
  await screen.findByText('Already booked.');
  await screen.findByText('Book anyway');
  click('Book Desk lamp');
  await waitFor(() => expect(onBooked).toHaveBeenCalledWith('undo-1'));
  expect(createExpense.mock.calls.map(([body]) => [body.currency, body.date, body.reject_duplicate])).toEqual([
    ['USD', '2026-08-21', true], ['USD', '2026-08-21', false]]);
  expect(screen.queryByText('Desk lamp')).toBeNull();
  expect(client.markEmailsSeen).not.toHaveBeenCalled();
});

it('marks a fetched email as read only after its last item, and does not list it twice', async () => {
  const mail = { ...lamp, uid: '7', source_email: 'Your order' };
  const fetchEmails = vi.fn().mockResolvedValue({
    checked: 2, candidates: [mail, { ...mail, description: 'Bulb' }], uids_without_candidates: ['8'],
  });
  const { client } = open({ fetchEmails });
  click('Fetch unread emails');
  await waitFor(() => expect(client.markEmailsSeen.mock.calls).toEqual([[['8'], 'csrf']]));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Fetch unread emails', hidden: true })).toBeEnabled());
  click('Fetch unread emails');
  await waitFor(() => expect(client.markEmailsSeen).toHaveBeenCalledTimes(2));
  expect(screen.getAllByText('Bulb', { exact: false })).toHaveLength(1);

  click('Discard Bulb');
  await waitFor(() => expect(screen.queryByText('Bulb', { exact: false })).toBeNull());
  expect(client.markEmailsSeen).toHaveBeenCalledTimes(2);
  click('Book Desk lamp');
  await waitFor(() => expect(client.markEmailsSeen).toHaveBeenLastCalledWith(['7'], 'csrf'));
});

it('shows why the inbox could not be read', async () => {
  open({ fetchEmails: vi.fn().mockRejectedValue(new Error('Not configured')) });
  click('Fetch unread emails');
  expect(await screen.findByText('Not configured')).toBeInTheDocument();
});

it('uses the currency of the email, and books nothing until an unknown one is chosen', async () => {
  const { client } = open({ parseEmail: vi.fn().mockResolvedValue({ candidates: [
    { ...lamp, currency: 'RSD' }, { ...lamp, description: 'Bulb', currency: null }] }) });
  fireEvent.change(screen.getByLabelText('Email text'), { target: { value: 'an order' } });
  click('Find items');
  expect(await screen.findByLabelText('Currency of Desk lamp')).toHaveValue('RSD');
  const book = screen.getByRole('button', { name: 'Book Bulb', hidden: true });
  expect(book).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Currency of Bulb'), { target: { value: 'USD' } });
  expect(book).toBeEnabled();
  fireEvent.click(book);
  await waitFor(() => expect(client.createExpense).toHaveBeenCalledWith(
    expect.objectContaining({ description: 'Bulb', currency: 'USD' }), 'csrf', expect.anything()));
});

it('books nothing until one of two possible amounts is chosen', async () => {
  const { client } = open({ parseEmail: vi.fn().mockResolvedValue({ candidates: [
    { ...lamp, amount: 2350.4, other_amount: 350.4 }] }) });
  fireEvent.change(screen.getByLabelText('Email text'), { target: { value: 'an order' } });
  click('Find items');
  const amount = await screen.findByLabelText('Amount of Desk lamp');
  const book = screen.getByRole('button', { name: 'Book Desk lamp', hidden: true });
  expect(book).toBeDisabled();
  fireEvent.change(amount, { target: { value: '350.4' } });
  expect(book).toBeEnabled();
  fireEvent.click(book);
  await waitFor(() => expect(client.createExpense).toHaveBeenCalledWith(
    expect.objectContaining({ amount: 350.4 }), 'csrf', expect.anything()));
});
