import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { RewardsPage } from './RewardsPage';
import type { ApiClient, RewardsResponse } from '../api/client';

afterEach(cleanup);

// Pinned GET /api/web/v1/rewards shape (Wave 5G, unit G5): fun-money band
// with the clamped progress ratio and active bonus, streak metrics, the
// badge wall with persisted earned dates and locked progress hints, the
// recent unlocks feed, the next-milestone hint, and the custom milestones
// with live metric values.
const data: RewardsResponse = {
  as_of: '2026-10-04',
  fun_money: { spent_eur: 40.0, allowance_eur: 120.0, bonus_eur: 20.0, progress_ratio: 40.0 / 120.0,
    base_eur: 100, categories: ['Entertainment'], category_options: ['Food', 'Entertainment'],
    queued_bonuses: [{ month: '2026-11', amount_eur: 5 }], revision: 'f1' },
  streak: 2,
  best_streak: 5,
  milestones: {
    catalog_total: 42,
    earned_count: 1,
    earned: [{ id: 'first_expense', earned_at: '2026-10-01T12:30:00' }],
    next_hint: '10+ coffee & snack runs in a month earn the Caffeine Addict badge ☕',
  },
  badges: [
    { id: 'first_expense', title: 'First Step', icon: '🎯', desc: 'Logged your first expense',
      reward_eur: 0, earned: true, earned_at: '2026-10-01T12:30:00', progress_hint: null },
    { id: 'raise_earned', title: 'Level Up', icon: '📈', desc: 'Got a raise',
      reward_eur: 20, earned: false, earned_at: null, progress_hint: '0/1' },
    { id: 'expenses_50', title: 'Data Driven', icon: '📊', desc: 'Logged 50 expenses',
      reward_eur: 0, earned: false, earned_at: null, progress_hint: '2/50' },
  ],
  recent_unlocks: [
    { id: 'first_expense', title: 'First Step', icon: '🎯', earned_at: '2026-10-01T12:30:00' },
  ],
  custom_milestones: [
    { id: 'ms-1', title: 'Log two expenses', metric: 'expenses_count',
      metric_label: 'Expenses logged (count)', target: 2, reward_eur: 5,
      value: 2, progress: 1, achieved: true, achieved_at: '2026-10-02T08:00:00', revision: 'm1' },
    { id: 'ms-2', title: 'Save a buffer', metric: 'savings_balance',
      metric_label: 'Savings balance (EUR)', target: 100, reward_eur: 20,
      value: 40, progress: 0.4, achieved: false, achieved_at: null, revision: 'm2' },
  ],
  metrics: [{ id: 'expenses_count', label: 'Expenses logged (count)' }, { id: 'savings_balance', label: 'Savings balance (EUR)' }],
};

function baseClient(overrides: Partial<Record<keyof ApiClient, unknown>> = {}) {
  return {
    rewards: vi.fn().mockResolvedValue(data),
    checkRewards: vi.fn().mockResolvedValue({ awarded: [] }),
    ...overrides,
  } as unknown as ApiClient;
}

describe('RewardsPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { rewards: vi.fn() } as unknown as ApiClient;
    render(<RewardsPage client={client} live={false} csrfToken={null} />);
    expect(screen.getByRole('heading', { name: 'Rewards' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Rewards are ready for the next feature slice.' })).toBeInTheDocument();
    expect(client.rewards).not.toHaveBeenCalled();
  });

  it('renders the fun-money band, streaks and hint from the GET payload', async () => {
    const client = baseClient();
    render(<RewardsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByRole('heading', { name: 'Rewards' })).toBeInTheDocument();
    expect(screen.getByText('€40.00')).toBeInTheDocument();
    expect(screen.getByText('€120.00')).toBeInTheDocument();
    expect(screen.getByText('1/42')).toBeInTheDocument();
    expect(screen.getByText(
      '€40.00 of €120.00 (33%) spent this month · incl. +€20.00 milestone bonus',
    )).toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: 'Fun money spent this month' }))
      .toHaveAttribute('aria-valuenow', '33');
    expect(screen.getByText('2 days')).toBeInTheDocument();
    expect(screen.getByText('5 days')).toBeInTheDocument();
    expect(screen.getByText(/Caffeine Addict badge/)).toBeInTheDocument();
    // read-only page: exactly one GET, no other client traffic
    expect(client.rewards).toHaveBeenCalledTimes(1);
    expect(client.rewards).toHaveBeenCalledWith();
  });

  it('renders the badge wall with earned dates, rewards and locked hints', async () => {
    const client = baseClient();
    render(<RewardsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByRole('heading', { name: 'Badge wall (1/42)' })).toBeInTheDocument();
    const earned = within(screen.getByLabelText('Earned badges'));
    expect(earned.getByText('🎯 First Step')).toBeInTheDocument();
    expect(earned.getByText('· Earned 01 Oct 2026')).toBeInTheDocument();
    const locked = within(screen.getByLabelText('Locked badges'));
    expect(locked.getByText('🔒 Level Up')).toBeInTheDocument();
    expect(locked.getByText('· Got a raise · 0/1')).toBeInTheDocument();
    expect(locked.getByText('🔒 Data Driven')).toBeInTheDocument();
    expect(locked.getByText('· Logged 50 expenses · 2/50')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Earned badges (1)' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Locked badges (2)' })).toBeInTheDocument();
  });

  it('renders recent unlocks and the read-only custom milestones', async () => {
    const client = baseClient();
    render(<RewardsPage client={client} live csrfToken="csrf" />);
    const unlocks = within(await screen.findByLabelText('Recent unlock feed'));
    expect(unlocks.getByText('🎯 First Step')).toBeInTheDocument();
    expect(unlocks.getByText('01 Oct 2026')).toBeInTheDocument();

    const customs = within(screen.getByLabelText('Custom milestones'));
    expect(customs.getByText('🏁 Log two expenses')).toBeInTheDocument();
    expect(customs.getByText(
      'Expenses logged (count): 2.0/2.0 · achieved 02 Oct 2026',
    )).toBeInTheDocument();
    expect(customs.getByText('🎯 Save a buffer')).toBeInTheDocument();
    expect(customs.getByText(
      'Savings balance (EUR): 40.0/100.0 · +€20.00 fun money',
    )).toBeInTheDocument();
    expect(customs.getByRole('progressbar', { name: 'Save a buffer progress' }))
      .toHaveAttribute('aria-valuenow', '40');
  });

  it('keeps an achieved milestone at a full bar when its live metric regresses', async () => {
    const regressed: RewardsResponse = {
      ...data,
      custom_milestones: [
        { ...data.custom_milestones[0], value: 40, progress: 0.4 }, // achieved, metric since regressed
        data.custom_milestones[1],
      ],
    };
    const client = baseClient({ rewards: vi.fn().mockResolvedValue(regressed) });
    render(<RewardsPage client={client} live csrfToken="csrf" />);
    // legacy parity: achieved coalesces the bar to 100% despite progress 0.4…
    expect(await screen.findByRole('progressbar', { name: 'Log two expenses progress' }))
      .toHaveAttribute('aria-valuenow', '100');
    // …while an unachieved milestone still mirrors live progress.
    expect(screen.getByRole('progressbar', { name: 'Save a buffer progress' }))
      .toHaveAttribute('aria-valuenow', '40');
  });

  it('shows the fresh-account empty states when nothing is unlocked yet', async () => {
    const empty: RewardsResponse = {
      ...data,
      fun_money: { ...data.fun_money, spent_eur: 0, allowance_eur: 0, bonus_eur: 0, progress_ratio: 0, base_eur: 0, queued_bonuses: [] },
      streak: 0,
      best_streak: 0,
      milestones: { catalog_total: 42, earned_count: 0, earned: [], next_hint: null },
      badges: [],
      recent_unlocks: [],
      custom_milestones: [],
    };
    const client = baseClient({ rewards: vi.fn().mockResolvedValue(empty) });
    render(<RewardsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByText(
      'Set your monthly fun-money allowance below to start tracking it.',
    )).toBeInTheDocument();
    expect(screen.getAllByText('0 days')).toHaveLength(2);
    expect(screen.getAllByRole('status', {
      name: 'No badges unlocked yet — log your first expense to start!',
    })).toHaveLength(2);
    expect(screen.queryByLabelText('Earned badges')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Locked badges')).toBeInTheDocument();
    expect(screen.getByRole('status', {
      name: 'No custom milestones yet — create your first above.',
    })).toBeInTheDocument();
    expect(screen.queryByText(/💡/)).not.toBeInTheDocument();
  });

  it('shows the full-page error state when the rewards read fails', async () => {
    const client = baseClient({ rewards: vi.fn().mockRejectedValue(new Error('boom')) });
    render(<RewardsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByRole('alert')).toHaveTextContent('boom');
    expect(screen.queryByRole('heading', { name: 'Badge wall (1/42)' })).not.toBeInTheDocument();
  });

  const ok = { changed: true, revision: 2, affected_ids: [], message: 'Done.' };

  it('awards what was reached before it loads the page', async () => {
    const checkRewards = vi.fn().mockResolvedValue({ awarded: [{ title: 'Buffer', icon: '🎯', reward_eur: 20 }] });
    const client = baseClient({ checkRewards });
    render(<RewardsPage client={client} live csrfToken="csrf" />);
    expect(await screen.findByText(/Unlocked: 🎯 Buffer · \+€20.00 fun money next month/)).toBeInTheDocument();
    expect(checkRewards.mock.invocationCallOrder[0]).toBeLessThan(
      (client.rewards as ReturnType<typeof vi.fn>).mock.invocationCallOrder[0]);
  });

  it('edits the allowance without the bonus, and the pool', async () => {
    const saveFunMoney = vi.fn().mockResolvedValue(ok);
    render(<RewardsPage client={baseClient({ saveFunMoney })} live csrfToken="csrf" />);
    const form = within(await screen.findByRole('form', { name: 'Edit fun money', hidden: true }));
    expect(form.getByLabelText('Monthly fun money (EUR)')).toHaveValue(100);
    fireEvent.change(form.getByLabelText('Monthly fun money (EUR)'), { target: { value: '80' } });
    fireEvent.click(form.getByLabelText('Food'));
    fireEvent.click(form.getByRole('button', { name: 'Save fun money', hidden: true }));
    await waitFor(() => expect(saveFunMoney).toHaveBeenCalledWith(
      { amount_eur: 80, categories: ['Entertainment', 'Food'] }, 'csrf', 'f1', expect.any(String)));
    expect(screen.getByText('🎁 Bonus for 2026-11: +€5.00 fun money')).toBeInTheDocument();
  });

  it('creates a milestone, and asks before it deletes one', async () => {
    const addMilestone = vi.fn().mockResolvedValue(ok);
    const deleteMilestone = vi.fn().mockResolvedValue(ok);
    render(<RewardsPage client={baseClient({ addMilestone, deleteMilestone })} live csrfToken="csrf" />);
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'Save more' } });
    fireEvent.change(screen.getByLabelText('What to measure'), { target: { value: 'savings_balance' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create milestone' }));
    await waitFor(() => expect(addMilestone).toHaveBeenCalledWith(
      { title: 'Save more', metric: 'savings_balance', target: 100, reward_eur: 20 }, 'csrf', expect.any(String)));
    await waitFor(() => expect(screen.getByLabelText('Name')).toHaveValue(''));
    fireEvent.click(screen.getByRole('button', { name: 'Delete Save a buffer' }));
    expect(deleteMilestone).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Yes, delete Save a buffer' }));
    await waitFor(() => expect(deleteMilestone).toHaveBeenCalledWith('ms-2', 'csrf', 'm2', expect.any(String)));
  });
});
