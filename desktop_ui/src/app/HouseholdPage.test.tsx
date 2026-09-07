import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { HouseholdPage } from './HouseholdPage';
import type { ApiClient, HouseholdResponse } from '../api/client';

afterEach(cleanup);

const data: HouseholdResponse = {
  household: {
    id: 1, name: 'Family', membership_revision: 2,
    members: [{ id: 7, display_name: 'Alex' }, { id: 8, display_name: 'Sam' }],
  },
};

describe('HouseholdPage', () => {
  it('renders the no-household state', async () => {
    const client = { household: vi.fn().mockResolvedValue({ household: null }) } as unknown as ApiClient;
    render(<HouseholdPage client={client} live />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Household' })).toBeInTheDocument());
    expect(screen.getByRole('status', { name: 'You are not part of a household yet.' })).toBeInTheDocument();
  });

  it('renders members without invite secrets', async () => {
    const client = { household: vi.fn().mockResolvedValue(data) } as unknown as ApiClient;
    render(<HouseholdPage client={client} live />);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Family' })).toBeInTheDocument());
    expect(screen.getByText('Alex')).toBeInTheDocument();
    expect(screen.getByText('Sam')).toBeInTheDocument();
  });
});
