import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TravelPage } from './TravelPage';
import type { ApiClient, TravelResponse } from '../api/client';

afterEach(cleanup);

// Legacy new-trip dialog defaults (app_pages/travel.py): +30/+37 days.
function isoDaysFromToday(days: number): string {
  const value = new Date();
  value.setDate(value.getDate() + days);
  return value.toISOString().slice(0, 10);
}

const data: TravelResponse = {
  as_of: '2026-09-05',
  trips: [{
    id: 'trip-1', name: 'Lisbon', destination: 'Portugal',
    start_date: '2026-10-01', end_date: '2026-10-08',
    envelope_eur: 800, envelope_amount: 800, envelope_currency: 'EUR', dest_currency: 'EUR',
    spent_eur: 250, remaining_eur: 550, status: 'UPCOMING', revision: 1,
    latitude: null, longitude: null, geocoded_at: null,
    checklist_done: 1, checklist_total: 2,
    checklist: [{ text: 'passport', done: false }, { text: 'camera', done: true }],
  }],
  total_envelope_eur: 800, total_spent_eur: 250,
};

describe('TravelPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { travel: vi.fn() } as unknown as ApiClient;
    render(<TravelPage client={client} live={false} csrfToken={null} />);
    expect(screen.getByRole('heading', { name: 'Travel' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Travel is ready for the next feature slice.' })).toBeInTheDocument();
  });

  it('renders the service-backed trip envelopes', async () => {
    const client = { travel: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<TravelPage client={client} live csrfToken={null} />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Travel' })).toBeInTheDocument());
    expect(screen.getByRole('table', { name: 'Travel trips' })).toBeInTheDocument();
    expect(screen.getByText('Lisbon')).toBeInTheDocument();
    expect(screen.getByText('€800.00')).toBeInTheDocument();
    expect(screen.getByText('€550.00')).toBeInTheDocument();
  });

  it('creates a trip with the legacy form defaults and shows the server message', async () => {
    const client = {
      travel: vi.fn().mockResolvedValue(data),
      createTrip: vi.fn().mockResolvedValue({
        changed: true, revision: 2, affected_ids: ['trip-2'], undo_token: null,
        message: 'Trip **Porto** created.', trip_id: 'trip-2',
      }),
    } as unknown as ApiClient;
    render(<TravelPage client={client} live csrfToken="csrf" />);
    await waitFor(() => expect(screen.getByLabelText('Trip name')).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('Trip name'), { target: { value: 'Porto' } });
    fireEvent.change(screen.getByLabelText('Participants (comma-separated, optional)'),
      { target: { value: ' Ann , Ben, ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create trip' }));

    await waitFor(() => expect(client.createTrip).toHaveBeenCalledTimes(1));
    // Pinned call shape: defaults +30/+37 days, EUR envelope 0, parsed list.
    expect(client.createTrip).toHaveBeenCalledWith({
      name: 'Porto', destination: '',
      start_date: isoDaysFromToday(30), end_date: isoDaysFromToday(37),
      envelope_eur: 0, participants: ['Ann', 'Ben'],
    }, 'csrf', expect.any(String));
    // Server success wording surfaces verbatim.
    await waitFor(() => expect(screen.getByRole('status',
      { name: 'Trip **Porto** created.' })).toBeInTheDocument());
  });

  it('surfaces server guard messages verbatim via role="alert"', async () => {
    const client = {
      travel: vi.fn().mockResolvedValue(data),
      createTrip: vi.fn().mockRejectedValue(
        Object.assign(new Error('A name and a valid date range are required.'),
          { status: 422, code: 'MUTATION_REJECTED' })),
    } as unknown as ApiClient;
    render(<TravelPage client={client} live csrfToken="csrf" />);
    await waitFor(() => expect(screen.getByLabelText('Trip name')).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('Trip name'), { target: { value: 'X' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create trip' }));

    await waitFor(() => expect(screen.getByRole('alert',
      { name: 'A name and a valid date range are required.' })).toBeInTheDocument());
  });

  it('deletes a trip only after the two-step confirmation', async () => {
    const client = {
      travel: vi.fn().mockResolvedValue(data),
      deleteTrip: vi.fn().mockResolvedValue({
        changed: true, revision: 3, affected_ids: ['trip-1'], undo_token: null,
        message: 'Trip deleted.', trip_id: 'trip-1',
      }),
    } as unknown as ApiClient;
    render(<TravelPage client={client} live csrfToken="csrf" />);
    await waitFor(() => expect(screen.getByRole('button',
      { name: 'Delete Lisbon' })).toBeInTheDocument());

    // Step one arms the confirmation; nothing is called yet.
    fireEvent.click(screen.getByRole('button', { name: 'Delete Lisbon' }));
    expect(client.deleteTrip).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Confirm delete Lisbon' })).toBeInTheDocument();

    // Cancel disarms without deleting.
    fireEvent.click(screen.getByRole('button', { name: 'Cancel delete Lisbon' }));
    expect(screen.queryByRole('button', { name: 'Confirm delete Lisbon' })).not.toBeInTheDocument();

    // Step two deletes and surfaces the server wording.
    fireEvent.click(screen.getByRole('button', { name: 'Delete Lisbon' }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm delete Lisbon' }));
    await waitFor(() => expect(client.deleteTrip).toHaveBeenCalledWith(
      'trip-1', 'csrf', expect.any(String)));
    await waitFor(() => expect(screen.getByRole('status',
      { name: 'Trip deleted.' })).toBeInTheDocument());
  });

  it('expands the packing checklist and pins add/toggle update calls', async () => {
    const client = {
      travel: vi.fn().mockResolvedValue(data),
      updateTrip: vi.fn().mockResolvedValue({
        changed: true, revision: 4, affected_ids: ['trip-1'], undo_token: null,
        message: null, trip_id: 'trip-1',
      }),
    } as unknown as ApiClient;
    render(<TravelPage client={client} live csrfToken="csrf" />);
    await waitFor(() => expect(screen.getByRole('button',
      { name: 'Checklist for Lisbon' })).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Checklist for Lisbon' }));

    // Stored rows render as checkboxes (legacy expander parity).
    const passport = screen.getByRole('checkbox', { name: 'Mark passport packed' });
    expect(passport).not.toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Mark camera not packed' })).toBeChecked();

    // Toggling sends the FULL checklist with the flipped item.
    fireEvent.click(passport);
    await waitFor(() => expect(client.updateTrip).toHaveBeenCalledWith('trip-1', {
      checklist: [{ text: 'passport', done: true }, { text: 'camera', done: true }],
    }, 'csrf', expect.any(String)));

    // Adding an item appends {text, done:false}.
    fireEvent.change(screen.getByLabelText('Add item'), { target: { value: 'map' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add item' }));
    await waitFor(() => expect(client.updateTrip).toHaveBeenLastCalledWith('trip-1', {
      checklist: [
        { text: 'passport', done: false },
        { text: 'camera', done: true },
        { text: 'map', done: false },
      ],
    }, 'csrf', expect.any(String)));
  });
});
