import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { HouseholdPage } from './HouseholdPage';
import type { ApiClient, HouseholdMutationResponse, HouseholdResponse } from '../api/client';

afterEach(cleanup);

// Pinned GET /household shape (Wave 5G-G2 decision 3): owner_id, invite_code
// (visible to ALL members, legacy parity) and the household-level share
// config travel alongside the member list.
const householdData: HouseholdResponse = {
  household: {
    id: 1, name: 'Family', membership_revision: 2,
    owner_id: 7, invite_code: 'AB12CD34',
    share_prefs: { expenses: 'editable', budgets: 'hidden', income: 'hidden', loans: 'hidden' },
    members: [{ id: 7, display_name: 'Alex' }, { id: 8, display_name: 'Sam' }],
    spending_by_category: [{ category: 'Groceries', amount_eur: 70 }, { category: 'Travel', amount_eur: 30 }],
    spending_by_member: [{ member_id: 7, amount_eur: 85.5 }, { member_id: 8, amount_eur: 14.5 }],
  },
};

const noHousehold: HouseholdResponse = { household: null };

function mutationResult(message: string): HouseholdMutationResponse {
  return {
    changed: true, revision: null, affected_ids: [],
    undo_token: null, message, invite_code: null,
  };
}

function baseClient(overrides: Partial<Record<keyof ApiClient, unknown>> = {},
                    data: HouseholdResponse = householdData) {
  return {
    household: vi.fn().mockResolvedValue(data),
    me: vi.fn().mockResolvedValue({ id: 7 }),
    ...overrides,
  } as unknown as ApiClient;
}

describe('HouseholdPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { household: vi.fn() } as unknown as ApiClient;
    render(<HouseholdPage client={client} csrfToken="csrf-token" live={false} />);
    expect(screen.getByRole('heading', { name: 'Household' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Household is ready for the next feature slice.' })).toBeInTheDocument();
    expect(client.household).not.toHaveBeenCalled();
  });

  it('renders the no-household state with the create and join forms', async () => {
    const client = baseClient({ createHousehold: vi.fn(), joinHousehold: vi.fn() }, noHousehold);
    render(<HouseholdPage client={client} csrfToken="csrf-token" live />);
    expect(await screen.findByRole('status', { name: 'You are not part of a household yet.' })).toBeInTheDocument();
    expect(screen.getByLabelText('Household name')).toBeInTheDocument();
    expect(screen.getByLabelText('Invite code')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create household' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Join household' })).toBeDisabled();
  });

  it('shows combined spending by category and by member', async () => {
    render(<HouseholdPage client={baseClient()} csrfToken="csrf-token" live />);
    expect(await screen.findByRole('img', { name: 'Combined expenses: Groceries €70.00; Travel €30.00' })).toBeInTheDocument();
    expect(screen.getByText('€85.50')).toBeInTheDocument();
    expect(screen.getByText('€14.50')).toBeInTheDocument();
  });

  it('creates a household through the pinned POST body and surfaces the code flow', async () => {
    const createHousehold = vi.fn().mockResolvedValue(mutationResult('Household created!'));
    const client = baseClient({ createHousehold }, noHousehold);
    render(<HouseholdPage client={client} csrfToken="csrf-token" live />);
    await screen.findByRole('status', { name: 'You are not part of a household yet.' });
    fireEvent.change(screen.getByLabelText('Household name'), { target: { value: '  The Smiths  ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create household' }));
    await waitFor(() => expect(createHousehold).toHaveBeenCalledExactlyOnceWith(
      { name: 'The Smiths' }, 'csrf-token', expect.any(String)));
    expect(await screen.findByRole('status', { name: 'Household created!' })).toBeInTheDocument();
  });

  it('joins by invite code sending the trimmed code for the server to normalize', async () => {
    const joinHousehold = vi.fn().mockResolvedValue(mutationResult('Joined household!'));
    const client = baseClient({ joinHousehold }, noHousehold);
    render(<HouseholdPage client={client} csrfToken="csrf-token" live />);
    await screen.findByRole('status', { name: 'You are not part of a household yet.' });
    fireEvent.change(screen.getByLabelText('Invite code'), { target: { value: '  ab12cd34  ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Join household' }));
    await waitFor(() => expect(joinHousehold).toHaveBeenCalledExactlyOnceWith(
      { invite_code: 'ab12cd34' }, 'csrf-token', expect.any(String)));
  });

  it('renders members with the owner tag, the invite code, and kick affordances for the owner only', async () => {
    const client = baseClient({ kickHouseholdMember: vi.fn() });
    render(<HouseholdPage client={client} csrfToken="csrf-token" live />);
    expect(await screen.findByRole('heading', { name: 'Family' })).toBeInTheDocument();
    expect(screen.getByText('Alex · owner')).toBeInTheDocument();
    expect(screen.getAllByText('Sam')[0]).toBeInTheDocument();
    expect(screen.getByText('AB12CD34')).toBeInTheDocument();
    // owner (viewer 7) can kick the OTHER member but never themselves
    expect(screen.getByRole('button', { name: 'Remove Sam' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Remove Alex' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Regenerate invite code' })).toBeInTheDocument();
  });

  it('hides kick and share-prefs editing from non-owner members (legacy gating)', async () => {
    const client = baseClient({
      kickHouseholdMember: vi.fn(),
      me: vi.fn().mockResolvedValue({ id: 8 }),
    });
    render(<HouseholdPage client={client} csrfToken="csrf-token" live />);
    await screen.findByRole('heading', { name: 'Family' });
    expect(screen.queryByRole('button', { name: 'Remove Alex' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Remove Sam' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save sharing settings' })).not.toBeInTheDocument();
    // the current config stays readable for non-owners
    expect(screen.getByText('Budgets')).toBeInTheDocument();
    expect(screen.getAllByText('Hidden')).toHaveLength(3);   // budgets/income/loans
    expect(screen.getByRole('button', { name: 'Regenerate invite code' })).toBeInTheDocument();
  });

  it('saves only the CHANGED share areas through the pinned request shape', async () => {
    const saveHouseholdSharePrefs = vi.fn().mockResolvedValue(
      mutationResult('Sharing updated for everyone.'));
    const client = baseClient({ saveHouseholdSharePrefs });
    render(<HouseholdPage client={client} csrfToken="csrf-token" live />);
    const save = await screen.findByRole('button', { name: 'Save sharing settings' });
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Budgets'), { target: { value: 'visible' } });
    expect(save).toBeEnabled();
    fireEvent.click(save);
    await waitFor(() => expect(saveHouseholdSharePrefs).toHaveBeenCalledExactlyOnceWith(
      { prefs: { budgets: 'visible' } }, 'csrf-token', expect.any(String)));
    expect(await screen.findByRole('status', { name: 'Sharing updated for everyone.' })).toBeInTheDocument();
  });

  it('kicks a member through the ids-only path and refreshes', async () => {
    const kickHouseholdMember = vi.fn().mockResolvedValue(
      mutationResult('Sam removed from the household.'));
    const client = baseClient({ kickHouseholdMember });
    render(<HouseholdPage client={client} csrfToken="csrf-token" live />);
    fireEvent.click(await screen.findByRole('button', { name: 'Remove Sam' }));
    await waitFor(() => expect(kickHouseholdMember).toHaveBeenCalledExactlyOnceWith(
      8, 'csrf-token', expect.any(String)));
    expect(await screen.findByRole('status', { name: 'Sam removed from the household.' })).toBeInTheDocument();
  });

  it('confirms before leaving and then calls the leave endpoint', async () => {
    const leaveHousehold = vi.fn().mockResolvedValue(mutationResult('You left the household.'));
    const client = baseClient({ leaveHousehold });
    render(<HouseholdPage client={client} csrfToken="csrf-token" live />);
    await screen.findByRole('heading', { name: 'Family' });
    fireEvent.click(screen.getByRole('button', { name: 'Leave household' }));
    expect(screen.getByText('Are you sure you want to leave this household?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm leave' }));
    await waitFor(() => expect(leaveHousehold).toHaveBeenCalledExactlyOnceWith(
      'csrf-token', expect.any(String)));
  });

  it('regenerates the invite code for the rotating member', async () => {
    const regenerateHouseholdInvite = vi.fn().mockResolvedValue(
      mutationResult('Invite code rotated — the old one no longer works.'));
    const client = baseClient({ regenerateHouseholdInvite });
    render(<HouseholdPage client={client} csrfToken="csrf-token" live />);
    fireEvent.click(await screen.findByRole('button', { name: 'Regenerate invite code' }));
    await waitFor(() => expect(regenerateHouseholdInvite).toHaveBeenCalledExactlyOnceWith(
      'csrf-token', expect.any(String)));
  });

  it('surfaces exact server guard messages on a rejected mutation', async () => {
    const kickHouseholdMember = vi.fn().mockRejectedValue(
      Object.assign(new Error('Only the household owner can remove members.'), { status: 403 }));
    const client = baseClient({ kickHouseholdMember });
    render(<HouseholdPage client={client} csrfToken="csrf-token" live />);
    fireEvent.click(await screen.findByRole('button', { name: 'Remove Sam' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Only the household owner can remove members.');
  });

  it('shows the full-page error state when the household read fails', async () => {
    const client = baseClient({ household: vi.fn().mockRejectedValue(new Error('boom')) });
    render(<HouseholdPage client={client} csrfToken="csrf-token" live />);
    expect(await screen.findByRole('alert')).toHaveTextContent('boom');
  });
});
