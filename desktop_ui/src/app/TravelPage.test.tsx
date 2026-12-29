import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TravelPage } from './TravelPage';
import { paceLabel } from './TripDetails';
import type { ApiClient, TravelBudgetSettings, TravelResponse } from '../api/client';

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
    participants: ['Ann', 'Ben'], days: 8, elapsed_days: 0, per_day_eur: 100,
    planned_to_date_eur: 0, pace: 'none', pace_series: [],
    savings_gap_eur: 300, savings_per_month_eur: 150,
  }],
  total_envelope_eur: 800, total_spent_eur: 250,
};

const settings: TravelBudgetSettings = {
  budget_eur: 1200, categories: ['Travel › '], revision: 'rev-1',
  options: ['Travel › ', 'Food › ', 'Travel › Hotels'],
};

// The calls that the page makes on load, besides `travel`.
function onLoad() {
  return {
    bootstrap: vi.fn().mockResolvedValue({ rates: { USD: 1.1, EUR: 1, JPY: 160 } }),
    travelOverview: vi.fn().mockResolvedValue({
      start: '2026-01-01', through: '2026-12-31', years: [2026, 2025],
      spent_eur: 1500, budget_eur: 1200, months: [{ month: '2026-03', spent_eur: 1500 }],
      vacation_saved_eur: null,
    }),
    travelSettings: vi.fn().mockResolvedValue(settings),
  };
}

const saved = { changed: true, revision: 4, affected_ids: [], undo_token: null, message: 'Travel budget saved.' };

describe('TravelPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { travel: vi.fn() } as unknown as ApiClient;
    render(<TravelPage client={client} live={false} csrfToken={null} />);
    expect(screen.getByRole('heading', { name: 'Travel' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Travel is ready for the next feature slice.' })).toBeInTheDocument();
  });

  it('renders the service-backed trip envelopes', async () => {
    const client = { ...onLoad(), travel: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<TravelPage client={client} live csrfToken={null} />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Travel' })).toBeInTheDocument());
    expect(screen.getByRole('table', { name: 'Travel trips' })).toBeInTheDocument();
    expect(screen.getByText('Lisbon')).toBeInTheDocument();
    expect(screen.getByText('€800.00')).toBeInTheDocument();
    expect(screen.getByText('€550.00')).toBeInTheDocument();
  });

  it('creates a trip with the legacy form defaults and shows the server message', async () => {
    const client = {
      ...onLoad(), travel: vi.fn().mockResolvedValue(data),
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
    await screen.findByRole('option', { name: 'JPY' });
    fireEvent.change(screen.getByLabelText('Local currency'), { target: { value: 'JPY' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create trip' }));

    await waitFor(() => expect(client.createTrip).toHaveBeenCalledTimes(1));
    // Pinned call shape: defaults +30/+37 days, EUR envelope 0, parsed list.
    expect(client.createTrip).toHaveBeenCalledWith({
      name: 'Porto', destination: '',
      start_date: isoDaysFromToday(30), end_date: isoDaysFromToday(37),
      envelope_eur: 0, dest_currency: 'JPY', participants: ['Ann', 'Ben'],
    }, 'csrf', expect.any(String));
    // Server success wording surfaces verbatim.
    await waitFor(() => expect(screen.getByRole('status',
      { name: 'Trip **Porto** created.' })).toBeInTheDocument());
  });

  it('surfaces server guard messages verbatim via role="alert"', async () => {
    const client = {
      ...onLoad(), travel: vi.fn().mockResolvedValue(data),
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
      ...onLoad(), travel: vi.fn().mockResolvedValue(data),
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
      'trip-1', 1, 'csrf', expect.any(String)));
    await waitFor(() => expect(screen.getByRole('status',
      { name: 'Trip deleted.' })).toBeInTheDocument());
  });

  it('expands the packing checklist and pins add/toggle update calls', async () => {
    const client = {
      ...onLoad(), travel: vi.fn().mockResolvedValue(data),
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
    }, 1, 'csrf', expect.any(String)));

    // Adding an item appends {text, done:false}.
    fireEvent.change(screen.getByLabelText('Add item'), { target: { value: 'map' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add item' }));
    await waitFor(() => expect(client.updateTrip).toHaveBeenLastCalledWith('trip-1', {
      checklist: [
        { text: 'passport', done: false },
        { text: 'camera', done: true },
        { text: 'map', done: false },
      ],
    }, 1, 'csrf', expect.any(String)));
  });

  it('shows the current trip after a change elsewhere', async () => {
    const changed = { ...data, trips: data.trips.map((trip) => ({
      ...trip, revision: 2, checklist: [{ text: 'map', done: false }],
      checklist_done: 0, checklist_total: 1 })) };
    const client = {
      ...onLoad(), travel: vi.fn().mockResolvedValueOnce(data).mockResolvedValue(changed),
      updateTrip: vi.fn().mockRejectedValue(Object.assign(
        new Error('This trip was changed elsewhere.'),
        { status: 409, code: 'TRIP_REVISION_CONFLICT' })),
    } as unknown as ApiClient;
    render(<TravelPage client={client} live csrfToken="csrf" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Checklist for Lisbon' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Mark passport packed' }));
    expect(await screen.findByRole('checkbox', { name: 'Mark map packed' })).toBeInTheDocument();
    expect(screen.getByRole('alert', { name: 'This trip was changed elsewhere.' })).toBeInTheDocument();
  });

  it('shows the budget of the chosen period', async () => {
    const client = { ...onLoad(), travel: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<TravelPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByText('125% used. The budget for this period is exceeded by €300.00.')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: /2026-03 €1,500.00/ })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Travel period'), { target: { value: 'Quarter' } });
    fireEvent.change(screen.getByLabelText('Year'), { target: { value: '2025' } });
    fireEvent.change(screen.getByLabelText('Quarter'), { target: { value: '4' } });
    await waitFor(() => expect(client.travelOverview).toHaveBeenLastCalledWith('2025-10-01', '2025-12-31'));
    fireEvent.change(screen.getByLabelText('Travel period'), { target: { value: 'Month' } });
    fireEvent.change(screen.getByLabelText('Month'), { target: { value: '2' } });
    await waitFor(() => expect(client.travelOverview).toHaveBeenLastCalledWith('2025-02-01', '2025-02-28'));
  });

  it('separates all travel spending from trips when there is no trip and no budget', async () => {
    // Eight travel rows of 80 EUR, one per month from January to August.
    const travelOverview = vi.fn(async (start: string, through: string) => {
      const months = [1, 2, 3, 4, 5, 6, 7, 8].map((month) => `2026-0${month}`)
        .filter((month) => month >= start.slice(0, 7) && month <= through.slice(0, 7))
        .map((month) => ({ month, spent_eur: 80 }));
      return { start, through, years: [2026], months, spent_eur: 80 * months.length,
        budget_eur: 0, vacation_saved_eur: null };
    });
    const client = {
      ...onLoad(), travelOverview,
      travel: vi.fn().mockResolvedValue({ ...data, trips: [], total_envelope_eur: 0, total_spent_eur: 0 }),
    } as unknown as ApiClient;
    render(<TravelPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByText('No trips yet, so no spending belongs to a trip.')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Travel period'), { target: { value: 'Custom' } });
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-01-01' } });
    fireEvent.change(screen.getByLabelText('Through'), { target: { value: '2026-12-31' } });
    const spent = await screen.findByText('All travel spent · 2026-01-01 – 2026-12-31');
    expect(spent.parentElement).toHaveTextContent('€640.00');
    expect(screen.getByText(/^Travel budget · /).parentElement).toHaveTextContent('Not set');
    expect(screen.getByText('Balance vs budget').parentElement).toHaveTextContent('—');
    expect(screen.queryByText(/€0.00/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Create a trip' }));
    expect(screen.getByLabelText('Trip name')).toHaveFocus();
  });

  it('keeps the trip total and its label when the period changes', async () => {
    // One expense of 50 EUR is inside both trips. 30 EUR belongs to no trip.
    const trips = [{ ...data.trips[0], spent_eur: 50 },
      { ...data.trips[0], id: 'trip-2', name: 'Porto', spent_eur: 50 }];
    let answer: (value: unknown) => void = () => undefined;
    const year = { start: '', through: '', years: [2026], spent_eur: 80, budget_eur: 1200,
      months: [{ month: '2026-03', spent_eur: 80 }], vacation_saved_eur: null };
    const travelOverview = vi.fn()
      .mockImplementationOnce(async (start, through) => ({ ...year, start, through }))
      .mockImplementation((start, through) => new Promise((resolve) => {
        answer = () => resolve({ ...year, start, through, spent_eur: 30 });
      }));
    const client = {
      ...onLoad(), travelOverview,
      travel: vi.fn().mockResolvedValue({ ...data, trips, total_envelope_eur: 1600, total_spent_eur: 50 }),
    } as unknown as ApiClient;
    render(<TravelPage client={client} live csrfToken="csrf" />);
    const total = 'All trips: €50.00 spent of €1,600.00 in envelopes';
    expect(await screen.findByText(total)).toBeInTheDocument();
    expect(screen.getByText(/An expense inside two trips counts once here\./)).toBeInTheDocument();
    const thisYear = new Date().getFullYear();
    expect((await screen.findByText(`All travel spent · ${thisYear}`)).parentElement).toHaveTextContent('€80.00');
    expect(screen.queryByRole('button', { name: 'Create a trip' })).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Travel period'), { target: { value: 'Quarter' } });
    fireEvent.change(screen.getByLabelText('Quarter'), { target: { value: '1' } });
    // Until the answer comes, the old number keeps its own dates.
    expect(screen.getByText(`All travel spent · ${thisYear}-01-01 – ${thisYear}-12-31`).parentElement)
      .toHaveTextContent('€80.00');
    answer(undefined);
    expect((await screen.findByText(`All travel spent · Q1 ${thisYear}`)).parentElement).toHaveTextContent('€30.00');
    expect(screen.getByText(total)).toBeInTheDocument();
  });

  it('saves the travel budget with its revision and loads the new numbers', async () => {
    const client = {
      ...onLoad(), travel: vi.fn().mockResolvedValue(data),
      saveTravelSettings: vi.fn().mockResolvedValue(saved),
    } as unknown as ApiClient;
    render(<TravelPage client={client} live csrfToken="csrf" />);
    fireEvent.change(await screen.findByLabelText('Yearly travel budget (EUR)'), { target: { value: '2000' } });
    fireEvent.click(screen.getByLabelText('Food › (all)'));
    fireEvent.click(screen.getByLabelText('Travel › (all)'));
    fireEvent.click(screen.getByRole('button', { name: 'Save travel budget' }));
    await waitFor(() => expect(client.saveTravelSettings).toHaveBeenCalledWith(
      { budget_eur: 2000, categories: ['Food › '] }, 'csrf', 'rev-1', expect.any(String)));
    expect(await screen.findByText('Travel budget saved.')).toBeInTheDocument();
    expect(client.travelOverview).toHaveBeenCalledTimes(2);
    expect(client.travel).toHaveBeenCalledTimes(2);
  });

  it('labels the pacing of each trip', () => {
    const trip = data.trips[0];
    expect(paceLabel(trip)).toBe('Not started · 8 days · €100.00/day');
    const active = { ...trip, status: 'ACTIVE' as const, elapsed_days: 3, planned_to_date_eur: 300 };
    expect(paceLabel({ ...active, pace: 'on' })).toBe('On pace · Day 3/8 · €100.00/day');
    expect(paceLabel({ ...active, pace: 'fast' })).toBe('Faster than plan · Day 3/8 · €300.00 planned so far');
    expect(paceLabel({ ...active, envelope_eur: 0 })).toBe('No envelope');
    expect(paceLabel({ ...trip, status: 'PAST' })).toBe('Complete');
    expect(paceLabel({ ...trip, days: 0 })).toBe('No dates');
  });

  it('looks up a place and a forecast only after a click', async () => {
    const located = { ...data, trips: [{ ...data.trips[0], destination: 'Lisbon, Portugal', latitude: 38.7, longitude: -9.1 }] };
    const client = {
      ...onLoad(), travel: vi.fn().mockResolvedValueOnce(data).mockResolvedValue(located),
      travelPlaces: vi.fn().mockResolvedValue([{ name: 'Lisbon, Portugal', latitude: 38.7, longitude: -9.1 }]),
      tripWeather: vi.fn().mockResolvedValue([
        { date: '2026-10-01', t_max: 21, t_min: 12, precip_mm: 0 },
        { date: '2026-10-02', t_max: 19, t_min: 11, precip_mm: 4 }]),
      updateTrip: vi.fn().mockResolvedValue({ ...saved, trip_id: 'trip-1' }),
    } as unknown as ApiClient;
    render(<TravelPage client={client} live csrfToken="csrf" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Details for Lisbon' }));
    expect(screen.getByText(/Savings gap €300.00.*€150.00 per month/)).toBeInTheDocument();
    expect(client.travelPlaces).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /Show the forecast/ })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Look up' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Use Lisbon, Portugal' }));
    expect(client.travelPlaces).toHaveBeenCalledWith('Portugal');
    await waitFor(() => expect(client.updateTrip).toHaveBeenCalledWith('trip-1', {
      destination: 'Lisbon, Portugal', latitude: 38.7, longitude: -9.1,
    }, 1, 'csrf', expect.any(String)));
    const forecast = await screen.findByRole('button', { name: 'Show the forecast for Lisbon, Portugal' });
    expect(client.tripWeather).not.toHaveBeenCalled();
    fireEvent.click(forecast);
    expect(await screen.findByText(/Highest 21 °C, lowest 11 °C.*1 of 2 days/)).toBeInTheDocument();
  });
});
