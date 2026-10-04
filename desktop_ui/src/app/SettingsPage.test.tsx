import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { SettingsPage } from './SettingsPage';
import type { ApiClient, Bootstrap, SettingsUpdateInput, SettingsView } from '../api/client';

afterEach(cleanup);

const data: Bootstrap = {
  user_id: 1, revision: 4,
  settings: {
    default_currency: 'EUR', monthly_budget: 900, fun_money: 120,
    travel_budget: 300, salary_day: 27, bill_reminder_days: 3,
    agent_confirm_threshold_eur: 50,
  },
  rates: { EUR: 1, USD: 1.08 },
  taxonomy: { categories: ['Food'], subcategories: { Food: ['Groceries'] } },
  server_time: '2026-09-05T12:00:00Z',
};

// Pinned GET /settings shape (Wave 5G-G3): the strict allowlist — display
// name, display currency, the effective rate table and its live timestamp.
const settingsData: SettingsView = {
  display_name: 'Alex', default_currency: 'EUR',
  monthly_budget: 900, fun_money: 120, fun_categories: null,
  travel_budget: 300, travel_categories: null, salary_day: 27,
  bill_reminder_days: 3, agent_confirm_threshold_eur: 50,
  rates: { EUR: 1, USD: 1.08, RSD: 117 },
  rates_updated_at: null,
};

function mutationResult(message: string) {
  return { changed: true, revision: 5, affected_ids: ['1'], undo_token: null, message };
}

function baseClient(overrides: Partial<Record<keyof ApiClient, unknown>> = {}) {
  return {
    bootstrap: vi.fn().mockResolvedValue(data),
    settings: vi.fn().mockResolvedValue(settingsData),
    session: vi.fn().mockResolvedValue(
      { authenticated: true, user: { id: 7 }, csrf_token: 'csrf-token' }),
    updateSettings: vi.fn().mockResolvedValue(
      mutationResult('Saved — rates updated for every page.')),
    refreshRates: vi.fn().mockResolvedValue(mutationResult('Rates refreshed!')),
    ...overrides,
  } as unknown as ApiClient;
}

describe('SettingsPage', () => {
  it('renders a native empty placeholder when live data is unavailable', () => {
    const client = { bootstrap: vi.fn() } as unknown as ApiClient;
    render(<SettingsPage client={client} live={false} />);
    expect(screen.getByRole('heading', { name: 'Settings' })).toBeInTheDocument();
    expect(screen.getByRole('status', { name: 'Settings are ready for the next feature slice.' })).toBeInTheDocument();
  });

  it('renders the bootstrap-backed preferences and the editable view', async () => {
    const client = baseClient();
    render(<SettingsPage client={client} live />);
    expect(await screen.findByText('Default currency')).toBeInTheDocument();
    expect(screen.getByText('€900.00')).toBeInTheDocument();
    expect(screen.getByText('Salary day')).toBeInTheDocument();
    // the settings-view-driven editor seeds from the effective rates
    expect(screen.getByLabelText('Display name')).toHaveValue('Alex');
    expect(screen.getByLabelText('Default display currency')).toHaveValue('EUR');
    expect(screen.getByLabelText('1 EUR = ? USD')).toHaveValue(1.08);
    expect(screen.getByLabelText('1 EUR = ? RSD')).toHaveValue(117);
    expect(screen.getByRole('button', { name: 'Save settings' })).toBeDisabled();
  });

  it('saves ONLY the changed fields through the pinned PATCH body', async () => {
    const updateSettings = vi.fn().mockResolvedValue(
      mutationResult('Saved — rates updated for every page.'));
    const client = baseClient({ updateSettings });
    render(<SettingsPage client={client} live />);
    await screen.findByLabelText('Display name');
    fireEvent.change(screen.getByLabelText('Display name'),
                     { target: { value: '  Prim Person  ' } });
    fireEvent.change(screen.getByLabelText('Default display currency'),
                     { target: { value: 'USD' } });
    fireEvent.change(screen.getByLabelText('1 EUR = ? USD'),
                     { target: { value: '1.10' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save settings' }));
    await waitFor(() => expect(updateSettings).toHaveBeenCalledExactlyOnceWith(
      {
        display_name: 'Prim Person', currency: 'USD',
        rates: { USD: 1.1, RSD: 117 },
      },
      'csrf-token', expect.any(String)));
    // EUR never travels: the server rejects any EUR key in the PATCH rates
    // map ("'EUR' is not an editable rate currency") — 1 EUR = 1 is pinned
    // domain-side, so the draft's EUR row is display-only.
    const sent = updateSettings.mock.calls[0][0] as SettingsUpdateInput;
    expect(sent.rates).not.toHaveProperty('EUR');
    expect(await screen.findByRole('status', {
      name: 'Saved — rates updated for every page.',
    })).toBeInTheDocument();
  });

  it('keeps Save disabled until something changed (no accidental no-op PATCHes)', async () => {
    const updateSettings = vi.fn();
    const client = baseClient({ updateSettings });
    render(<SettingsPage client={client} live />);
    const save = await screen.findByRole('button', { name: 'Save settings' });
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByLabelText('1 EUR = ? RSD'),
                     { target: { value: '117.5' } });
    expect(save).toBeEnabled();
    expect(updateSettings).not.toHaveBeenCalled();
  });

  it('surfaces the exact rate-service failure message from the refresh outcome', async () => {
    const refreshRates = vi.fn().mockResolvedValue({
      changed: false, revision: null, affected_ids: [], undo_token: null,
      message: 'Couldn\'t reach the rate service — keeping your last known rates.',
    });
    const client = baseClient({ refreshRates });
    render(<SettingsPage client={client} live />);
    fireEvent.click(await screen.findByRole('button', { name: 'Refresh rates now' }));
    expect(refreshRates).toHaveBeenCalledExactlyOnceWith(
      'csrf-token', expect.any(String));
    expect(await screen.findByRole('status', {
      name: 'Couldn\'t reach the rate service — keeping your last known rates.',
    })).toBeInTheDocument();
  });

  it('surfaces exact server guard messages on a rejected save', async () => {
    const updateSettings = vi.fn().mockRejectedValue(
      Object.assign(new Error('Unsupported currency XYZ.'), { status: 422 }));
    const client = baseClient({ updateSettings });
    render(<SettingsPage client={client} live />);
    await screen.findByLabelText('Display name');
    fireEvent.change(screen.getByLabelText('Default display currency'),
                     { target: { value: 'USD' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save settings' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Unsupported currency XYZ.');
  });

  it('shows the full-page error state when the settings read fails', async () => {
    const client = baseClient({ settings: vi.fn().mockRejectedValue(new Error('boom')) });
    render(<SettingsPage client={client} live />);
    expect(await screen.findByRole('alert')).toHaveTextContent('boom');
  });
});
