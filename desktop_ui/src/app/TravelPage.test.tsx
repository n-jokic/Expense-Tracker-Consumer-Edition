import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TravelPage } from './TravelPage';
import type { ApiClient, TravelResponse } from '../api/client';

afterEach(cleanup);

const data: TravelResponse = {
  as_of: '2026-09-05',
  trips: [{
    id: 'trip-1', name: 'Lisbon', destination: 'Portugal',
    start_date: '2026-10-01', end_date: '2026-10-08',
    envelope_eur: 800, envelope_amount: 800, envelope_currency: 'EUR', dest_currency: 'EUR',
    spent_eur: 250, remaining_eur: 550, status: 'UPCOMING', revision: 1,
    latitude: null, longitude: null, geocoded_at: null,
    checklist_done: 2, checklist_total: 5,
  }],
  total_envelope_eur: 800, total_spent_eur: 250,
};

describe('TravelPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { travel: vi.fn() } as unknown as ApiClient;
    render(<TravelPage client={client} live={false} />);
    expect(screen.getByRole('heading', { name: 'Travel' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Travel is ready for the next feature slice.' })).toBeInTheDocument();
  });

  it('renders the service-backed trip envelopes', async () => {
    const client = { travel: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<TravelPage client={client} live />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Travel' })).toBeInTheDocument());
    expect(screen.getByRole('table', { name: 'Travel trips' })).toBeInTheDocument();
    expect(screen.getByText('Lisbon')).toBeInTheDocument();
    expect(screen.getByText('€800.00')).toBeInTheDocument();
    expect(screen.getByText('€550.00')).toBeInTheDocument();
  });
});
