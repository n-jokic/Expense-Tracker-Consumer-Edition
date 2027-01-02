import { describe, expect, it, vi } from 'vitest';
import { createApiClient, type DashboardInput } from './client';

describe('desktop API client', () => {
  it('sends cookies and startup secret exchange payloads', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ authenticated: false, user: null }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ ready: true }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');

    await client.session();
    await client.exchangeStartupSecret('secret');

    expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: 'include' });
    expect(fetchMock.mock.calls[1][1]).toMatchObject({
      method: 'POST', credentials: 'include',
      body: JSON.stringify({ secret: 'secret' }),
    });
  });

  it('sends CSRF on logout', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ authenticated: false }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    await createApiClient().logout('csrf');
    expect(fetchMock.mock.calls[0][1]).toMatchObject({
      method: 'DELETE', credentials: 'include', headers: { 'X-CSRF-Token': 'csrf' },
    });
  });

  it('sends CSRF and revision headers for dashboard edits', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 'board/1', revision: 2 }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    await createApiClient('http://127.0.0.1:9000').updateDashboard(
      'board/1', { name: 'Updated' }, 'csrf', 1,
    );
    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:9000/api/web/v1/dashboards/board%2F1');
    expect(fetchMock.mock.calls[0][1]).toMatchObject({
      method: 'PATCH', credentials: 'include',
      headers: { 'X-CSRF-Token': 'csrf', 'If-Match': '1' },
    });
  });

  it('requests a bounded, date-scoped Travel payload', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ as_of: '2026-08-30', trips: [] }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    await createApiClient('http://127.0.0.1:9000').travel('2026-08-30', 10);
    expect(fetchMock.mock.calls[0][0]).toBe(
      'http://127.0.0.1:9000/api/web/v1/travel?limit=10&as_of=2026-08-30',
    );
  });

  it('pins the Travel create-trip call shape (Wave 7)', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({
        changed: true, revision: 2, affected_ids: ['trip-1'],
        undo_token: null, message: 'Trip **Lisbon** created.', trip_id: 'trip-1',
      }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    await createApiClient('http://127.0.0.1:9000').createTrip(
      {
        name: 'Lisbon', destination: 'Portugal',
        start_date: '2026-10-01', end_date: '2026-10-08',
        envelope_eur: 800, participants: ['Ann'],
      },
      'csrf', 'travel-create-1',
    );
    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:9000/api/web/v1/travel/trips');
    expect(fetchMock.mock.calls[0][1]).toMatchObject({
      method: 'POST', credentials: 'include',
      headers: {
        'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf',
        'Idempotency-Key': 'travel-create-1',
      },
      body: JSON.stringify({
        name: 'Lisbon', destination: 'Portugal',
        start_date: '2026-10-01', end_date: '2026-10-08',
        envelope_eur: 800, participants: ['Ann'],
      }),
    });
  });

  it('pins the Travel checklist update and delete call shapes (Wave 7)', async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({
        changed: true, revision: 3, affected_ids: ['trip-1'],
        undo_token: null, message: null, trip_id: 'trip-1',
      }), { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    await client.updateTrip('trip-1',
      { checklist: [{ text: 'passport', done: true }] }, 4, 'csrf');
    await client.deleteTrip('trip 2', 7, 'csrf', 'travel-delete-1');
    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:9000/api/web/v1/travel/trips/trip-1/update');
    expect(fetchMock.mock.calls[0][1]).toMatchObject({
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf', 'If-Match': '4' },
      body: JSON.stringify({ checklist: [{ text: 'passport', done: true }] }),
    });
    // ids travel URL-encoded in paths; delete posts the empty marker body
    expect(fetchMock.mock.calls[1][0]).toBe('http://127.0.0.1:9000/api/web/v1/travel/trips/trip%202/delete');
    expect(fetchMock.mock.calls[1][1]).toMatchObject({
      method: 'POST', credentials: 'include',
      headers: { 'X-CSRF-Token': 'csrf', 'Idempotency-Key': 'travel-delete-1', 'If-Match': '7' },
      body: JSON.stringify({}),
    });
  });

  it('sends CSRF without dashboard revision headers for Activity mutations', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({
        changed: true, revision: 2, affected_ids: ['expense-1'],
        undo_token: null, message: 'Expense added.',
      }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    await createApiClient('http://127.0.0.1:9000').createExpense(
      { description: 'Coffee', amount: 2.5, currency: 'EUR' }, 'csrf',
    );
    expect(fetchMock.mock.calls[0][1]).toMatchObject({
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf' },
    });
    expect(fetchMock.mock.calls[0][1].headers).not.toHaveProperty('If-Match');
  });

  it('sends the same-operation idempotency key for Activity mutations', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({
        changed: true, revision: 2, affected_ids: ['expense-1'],
        undo_token: null, message: 'Expense added.',
      }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    await createApiClient().createExpense(
      { description: 'Coffee', amount: 2.5, currency: 'EUR' }, 'csrf', 'activity-create-1',
    );
    expect(fetchMock.mock.calls[0][1].headers).toMatchObject({
      'X-CSRF-Token': 'csrf', 'Idempotency-Key': 'activity-create-1',
    });
  });

  it('sends an idempotency key for dashboard creation and reuses it while retrying', async () => {
    const fetchMock = vi.fn()
      .mockRejectedValueOnce(new TypeError('network down'))
      .mockResolvedValue(new Response(JSON.stringify({ id: 'board-1', revision: 1 }), { status: 201 }));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    const body: DashboardInput = {
      name: 'Board', scope: 'PERSONAL',
      definition_json: { schema_version: 1, panels: [] },
      definition_version: 1, is_default: false,
    };
    await expect(client.createDashboard(body, 'csrf')).rejects.toBeInstanceOf(TypeError);
    await client.createDashboard(body, 'csrf');
    const firstHeaders = fetchMock.mock.calls[0][1].headers as Record<string, string>;
    const retryHeaders = fetchMock.mock.calls[1][1].headers as Record<string, string>;
    expect(firstHeaders['Idempotency-Key']).toBeTruthy();
    expect(retryHeaders['Idempotency-Key']).toBe(firstHeaders['Idempotency-Key']);
  });

  it('releases the dashboard key on a received rejection so a corrected payload can succeed', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        error: { code: 'DASHBOARD_NAME_EXISTS', message: 'Dashboard name already exists' },
      }), { status: 409 }))
      .mockImplementation(() =>
        Promise.resolve(new Response(JSON.stringify({ id: 'board-1', revision: 1 }), { status: 201 })));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    const body: DashboardInput = {
      name: 'Taken', scope: 'PERSONAL',
      definition_json: { schema_version: 1, panels: [] },
      definition_version: 1, is_default: false,
    };
    await expect(client.createDashboard(body, 'csrf')).rejects.toMatchObject({ status: 409 });
    const corrected = await client.createDashboard({ ...body, name: 'Free' }, 'csrf');
    expect(corrected).toMatchObject({ id: 'board-1' });
    const rejectedKey = (fetchMock.mock.calls[0][1].headers as Record<string, string>)['Idempotency-Key'];
    const correctedKey = (fetchMock.mock.calls[1][1].headers as Record<string, string>)['Idempotency-Key'];
    expect(rejectedKey).toBeTruthy();
    expect(correctedKey).not.toBe(rejectedKey);
  });

  it('starts a fresh idempotency key once a dashboard creation succeeded', async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({ id: 'board-1', revision: 1 }), { status: 201 })),
    );
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    const body: DashboardInput = {
      name: 'Board', scope: 'PERSONAL',
      definition_json: { schema_version: 1, panels: [] },
      definition_version: 1, is_default: false,
    };
    await client.createDashboard(body, 'csrf');
    await client.createDashboard({ ...body, name: 'Second' }, 'csrf');
    const firstKey = (fetchMock.mock.calls[0][1].headers as Record<string, string>)['Idempotency-Key'];
    const secondKey = (fetchMock.mock.calls[1][1].headers as Record<string, string>)['Idempotency-Key'];
    expect(secondKey).toBeTruthy();
    expect(secondKey).not.toBe(firstKey);
  });

  it('sends stable per-dashboard idempotency keys for dashboard update and delete', async () => {
    const ok = () =>
      Promise.resolve(new Response(JSON.stringify({ id: 'b1', revision: 2 }), { status: 200 }));
    const fetchMock = vi.fn()
      .mockRejectedValueOnce(new TypeError('network down'))
      .mockImplementation(ok);
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    await expect(client.updateDashboard('b1', { name: 'X' }, 'csrf', 1)).rejects.toBeInstanceOf(TypeError);
    await client.updateDashboard('b1', { name: 'X' }, 'csrf', 1);
    await client.updateDashboard('b1', { name: 'Y' }, 'csrf', 2);
    await client.deleteDashboard('b1', 'csrf', 2);
    const retryHeaders = fetchMock.mock.calls[1][1].headers as Record<string, string>;
    const nextActionHeaders = fetchMock.mock.calls[2][1].headers as Record<string, string>;
    const deleteHeaders = fetchMock.mock.calls[3][1].headers as Record<string, string>;
    expect(retryHeaders['Idempotency-Key']).toBeTruthy();
    expect(nextActionHeaders['Idempotency-Key']).not.toBe(retryHeaders['Idempotency-Key']);
    expect(deleteHeaders['Idempotency-Key']).toBeTruthy();
  });

  it('requests a bounded Plan period', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ period: { start: '2026-08-01', end_exclusive: '2026-09-01' } }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    await createApiClient('http://127.0.0.1:9000').plan('2026-08', 10);
    expect(fetchMock.mock.calls[0][0]).toBe(
      'http://127.0.0.1:9000/api/web/v1/plan?period=2026-08&limit=10',
    );
  });

  it('requests the plan budget rows of every month', async () => {
    const fetchMock = vi.fn().mockImplementation(
      () => Promise.resolve(new Response(JSON.stringify({ rows: [] }), { status: 200 })),
    );
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    await client.planBudgets();
    expect(fetchMock.mock.calls[0][0]).toBe(
      'http://127.0.0.1:9000/api/web/v1/plan/budgets?all_months=true',
    );
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: 'include' });
  });

  it('upserts plan budgets with CSRF and only sends an Idempotency-Key when provided', async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({
        changed: true, revision: 4, affected_ids: ['2026-9:Groceries:'],
        undo_token: null, message: 'Budget saved.',
      }), { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    const body = { year: 2026, month: 9, category: 'Groceries', subcategory: '', amount: 150, currency: 'EUR' };
    await client.upsertBudget(body, 'csrf', 'rev-1');
    await client.upsertBudget(body, 'csrf', 'rev-1', 'plan-upsert-1');
    const [withoutKey, withKey] = fetchMock.mock.calls;
    expect(withoutKey[0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/budgets');
    expect(withoutKey[1]).toMatchObject({ method: 'POST', credentials: 'include' });
    expect((withoutKey[1].headers as Record<string, string>)['Idempotency-Key']).toBeUndefined();
    expect(withKey[0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/budgets');
    expect(withKey[1].headers).toMatchObject({
      'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf', 'Idempotency-Key': 'plan-upsert-1',
      'If-Match': 'rev-1',
    });
    expect(JSON.parse(String(withKey[1].body))).toEqual(body);
  });

  it('parses the BUDGET_NOT_FOUND envelope and carries CSRF on budget deletes', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        error: { code: 'BUDGET_NOT_FOUND', message: 'Budget row not found' },
      }), { status: 404 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        changed: true, revision: 5, affected_ids: [], undo_token: null, message: 'Budget deleted.',
      }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    await expect(client.deleteBudget(17, 'csrf', 'rev-1', 'plan-delete-1')).rejects.toMatchObject({
      status: 404, message: 'Budget row not found',
    });
    await client.deleteBudget(17, 'csrf', 'rev-1', 'plan-delete-2');
    const [failed, ok] = fetchMock.mock.calls;
    expect(failed[0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/budgets/17');
    expect(failed[1]).toMatchObject({ method: 'DELETE', credentials: 'include' });
    expect(failed[1].headers).toMatchObject({ 'X-CSRF-Token': 'csrf', 'Idempotency-Key': 'plan-delete-1', 'If-Match': 'rev-1' });
    expect(ok[1].headers).toMatchObject({ 'Idempotency-Key': 'plan-delete-2' });
  });

  it('saves the overall monthly budget against the dedicated endpoint', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({
        changed: true, revision: 6, affected_ids: [], undo_token: null, message: 'Overall budget saved.',
      }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    await createApiClient('http://127.0.0.1:9000').setOverallBudget({ amount: 2400, currency: 'EUR' }, 'csrf', 'rev-1', 'overall-1');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://127.0.0.1:9000/api/web/v1/plan/budgets/overall');
    expect(init).toMatchObject({ method: 'POST', credentials: 'include' });
    expect(init.headers).toMatchObject({
      'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf', 'Idempotency-Key': 'overall-1',
      'If-Match': 'rev-1',
    });
    expect(JSON.parse(String(init.body))).toEqual({ amount: 2400, currency: 'EUR' });
  });

  it('fetches the savings goals list from the pinned GET endpoint', async () => {
    const goals = {
      goals: [{
        goal_name: 'House', balance_eur: 500, target_eur: 10000,
        interest_rate_pct: 1.5, progress: 0.05, currency: 'EUR',
      }],
      total_balance_eur: 500, interest_total_eur: 0, unallocated_eur: 1200,
    };
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(goals), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const result = await createApiClient('http://127.0.0.1:9000').savingsGoals();
    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/goals');
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: 'include' });
    expect(result.total_balance_eur).toBe(500);
    expect(result.goals[0]).toMatchObject({ goal_name: 'House', currency: 'EUR' });
  });

  it('creates savings goals with CSRF and only sends an Idempotency-Key when provided', async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({
        changed: true, revision: 8, affected_ids: ['savings-1'],
        undo_token: null, message: 'Savings goal created.',
      }), { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    const body = {
      goal_name: 'House', target_amount: 10000, currency: 'EUR', interest_rate_pct: 1.5,
      initial_deposit: { amount: 500, currency: 'EUR', date: '2026-09-06' },
    };
    await client.createSavingsGoal(body, 'csrf');
    await client.createSavingsGoal(body, 'csrf', 'savings-create-1');
    const [withoutKey, withKey] = fetchMock.mock.calls;
    expect(withoutKey[0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/goals');
    expect(withoutKey[1]).toMatchObject({ method: 'POST', credentials: 'include' });
    expect((withoutKey[1].headers as Record<string, string>)['Idempotency-Key']).toBeUndefined();
    expect(withKey[0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/goals');
    expect(withKey[1].headers).toMatchObject({
      'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf', 'Idempotency-Key': 'savings-create-1',
    });
    expect(JSON.parse(String(withKey[1].body))).toEqual(body);
  });

  it('surfaces the INSUFFICIENT_FUNDS envelope on a rejected deposit', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({
        error: { code: 'INSUFFICIENT_FUNDS', message: 'Insufficient funds: need 250.00 EUR, have 120.00 EUR.' },
      }), { status: 422 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    await expect(client.depositToSavings({ goal_name: 'House', amount: 250 }, 'csrf', 'sav-dep-1'))
      .rejects.toMatchObject({
        status: 422, code: 'INSUFFICIENT_FUNDS',
        message: 'Insufficient funds: need 250.00 EUR, have 120.00 EUR.',
      });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/deposit');
    expect(init).toMatchObject({ method: 'POST', credentials: 'include' });
    expect(init.headers).toMatchObject({
      'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf', 'Idempotency-Key': 'sav-dep-1',
    });
    expect(JSON.parse(String(init.body))).toEqual({ goal_name: 'House', amount: 250 });
  });

  it('sends the remaining savings mutations to their pinned endpoints', async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({
        changed: true, revision: 9, affected_ids: [], undo_token: null, message: 'ok.',
      }), { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    await client.renameSavingsGoal({ old_name: 'House', new_name: 'Home' }, 'csrf', 'rev-1', 'sav-rename-1');
    await client.archiveSavingsGoal({ goal_name: 'Home' }, 'csrf', 'rev-1', 'sav-archive-1');
    await client.withdrawFromSavings({ goal_name: 'Home', amount: 25, currency: 'EUR' }, 'csrf');
    await client.restoreSavingsRow('row/9', 'csrf', 'rev-1', 'sav-restore-1');
    const [rename, archive, withdraw, restore] = fetchMock.mock.calls;
    expect(rename[0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/goals/rename');
    expect(JSON.parse(String(rename[1].body))).toEqual({ old_name: 'House', new_name: 'Home' });
    expect(archive[0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/goals/archive');
    expect(JSON.parse(String(archive[1].body))).toEqual({ goal_name: 'Home' });
    expect(withdraw[0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/withdraw');
    expect((withdraw[1].headers as Record<string, string>)['Idempotency-Key']).toBeUndefined();
    expect(restore[0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/rows/row%2F9/restore');
    for (const [, init] of [rename, archive, restore]) {
      expect(init.headers).toMatchObject({ 'If-Match': 'rev-1' });
    }
    for (const call of fetchMock.mock.calls) {
      expect(call[1]).toMatchObject({ method: 'POST', credentials: 'include' });
      expect(call[1].headers).toMatchObject({ 'X-CSRF-Token': 'csrf' });
    }
  });

  it('fetches the savings term list from the pinned GET endpoint', async () => {
    const terms = {
      terms: [{
        id: 'term-1', goal_name: 'House', name: 'CD-12',
        amount_eur: 400, currency: 'EUR', annual_rate: 3,
        current_value_eur: 402.0, maturity_value_eur: 412.18,
        days_left: 365, matured: false,
        status: 'active', start_date: '2026-09-01', maturity_date: '2027-09-01',
      }],
      locked_eur: 402.0, count: 1,
    };
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(terms), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const result = await createApiClient('http://127.0.0.1:9000').savingsTerms();
    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/terms');
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: 'include' });
    expect(result.locked_eur).toBe(402.0);
    expect(result.count).toBe(1);
    expect(result.terms[0]).toMatchObject({ id: 'term-1', name: 'CD-12', status: 'active' });
  });

  it('opens a term deposit with the pinned payload, CSRF, and idempotency key', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({
        changed: true, revision: 14, affected_ids: ['term-1'],
        undo_token: null, message: 'Term deposit opened.',
      }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const body = {
      goal_name: 'House', name: 'CD-12', amount: 400, currency: 'EUR',
      annual_rate_pct: 3, start_date: '2026-09-01', maturity_date: '2027-09-01',
      notes: 'bank CD',
    };
    await createApiClient('http://127.0.0.1:9000').openSavingsTerm(body, 'csrf', 'term-open-1');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/terms');
    expect(init).toMatchObject({ method: 'POST', credentials: 'include' });
    expect(init.headers).toMatchObject({
      'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf', 'Idempotency-Key': 'term-open-1',
    });
    expect(JSON.parse(String(init.body))).toEqual(body);
  });

  it('surfaces INSUFFICIENT_FUNDS and GOAL_NOT_FOUND envelopes verbatim on a term open', async () => {
    const fundsMessage = "Goal 'House' holds 200.00 € — cannot lock 400.00 € into a term deposit.";
    const notFoundMessage = "Unknown savings goal 'Renovation'.";
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        error: { code: 'INSUFFICIENT_FUNDS', message: fundsMessage },
      }), { status: 422 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        error: { code: 'GOAL_NOT_FOUND', message: notFoundMessage },
      }), { status: 404 }));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    const body = {
      goal_name: 'House', name: 'CD-12', amount: 400, currency: 'EUR',
      annual_rate_pct: 3, start_date: '2026-09-01', maturity_date: '2027-09-01',
    };
    await expect(client.openSavingsTerm(body, 'csrf', 'term-open-1')).rejects.toMatchObject({
      status: 422, code: 'INSUFFICIENT_FUNDS', message: fundsMessage,
    });
    await expect(client.openSavingsTerm({ ...body, goal_name: 'Renovation' }, 'csrf', 'term-open-2'))
      .rejects.toMatchObject({
        status: 404, code: 'GOAL_NOT_FOUND', message: notFoundMessage,
      });
  });

  it('sends the term lifecycle mutations to their pinned endpoints', async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({
        changed: true, revision: 15, affected_ids: ['term/9'],
        undo_token: null, message: 'ok.',
      }), { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    await client.settleSavingsTerm('term/9', 'csrf', 'rev-1', 'term-settle-1');
    await client.archiveSavingsTerm('term/9', 'csrf', 'rev-1', 'term-archive-1');
    await client.restoreSavingsTerm('term/9', 'csrf', 'rev-1', 'term-restore-1');
    const [settle, archive, restore] = fetchMock.mock.calls;
    expect(settle[0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/terms/term%2F9/settle');
    expect(archive[0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/terms/term%2F9/archive');
    expect(restore[0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/terms/term%2F9/restore');
    for (const call of fetchMock.mock.calls) {
      expect(call[1]).toMatchObject({ method: 'POST', credentials: 'include' });
      expect(call[1].headers).toMatchObject({ 'X-CSRF-Token': 'csrf', 'If-Match': 'rev-1' });
      expect(JSON.parse(String(call[1].body))).toEqual({});
    }
  });

  it('posts monthly interest with an explicit asof or an empty body', async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({
        changed: true, revision: 16, affected_ids: ['sav-int-1'],
        undo_token: null, message: 'Interest posted.',
      }), { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    await client.postSavingsInterest({ asof: '2026-09-30' }, 'csrf', 'interest-1');
    await client.postSavingsInterest({}, 'csrf', 'interest-2');
    const [withAsof, withoutAsof] = fetchMock.mock.calls;
    for (const call of fetchMock.mock.calls) {
      expect(call[0]).toBe('http://127.0.0.1:9000/api/web/v1/plan/savings/interest/post');
      expect(call[1]).toMatchObject({ method: 'POST', credentials: 'include' });
      expect(call[1].headers).toMatchObject({ 'X-CSRF-Token': 'csrf' });
    }
    expect((withAsof[1].headers as Record<string, string>)['Idempotency-Key']).toBe('interest-1');
    expect(JSON.parse(String(withAsof[1].body))).toEqual({ asof: '2026-09-30' });
    expect(JSON.parse(String(withoutAsof[1].body))).toEqual({});
  });

  it('uploads receipt images as multipart with CSRF and no JSON content type', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true, engine: 'test', fields: {} }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const file = new File(['bytes'], 'receipt.png', { type: 'image/png' });
    await createApiClient('http://127.0.0.1:9000').analyzeReceipt(file, 'csrf');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://127.0.0.1:9000/api/web/v1/activity/receipts/analyze');
    expect(init).toMatchObject({ method: 'POST', credentials: 'include' });
    expect(init.body).toBeInstanceOf(FormData);
    expect((init.body as FormData).get('image')).toBe(file);
    expect(init.headers).toMatchObject({ 'X-CSRF-Token': 'csrf' });
    expect(init.headers).not.toHaveProperty('Content-Type');
    expect(init.headers).not.toHaveProperty('Idempotency-Key');
  });

  it('parses statements as multipart with the currency and sign options', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({
        format: 'csv', statement_currency: 'USD', invert_sign: true, unknown_currencies: [],
        rows: [], incoming_totals: [],
        counts: { total: 0, importable: 0, duplicate: 0, invalid: 0, unreadable: 0, incoming: 0 },
      }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const file = new File(['a,b'], 'statement.csv', { type: 'text/csv' });
    await createApiClient('http://127.0.0.1:9000').parseImport(file, 'USD', true, 'csrf');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://127.0.0.1:9000/api/web/v1/activity/import/parse');
    expect(init.body).toBeInstanceOf(FormData);
    const form = init.body as FormData;
    expect(form.get('file')).toBe(file);
    expect(form.get('statement_currency')).toBe('USD');
    expect(form.get('invert_sign')).toBe('true');
    expect(init.headers).toMatchObject({ 'X-CSRF-Token': 'csrf' });
  });

  it('applies imports with an Idempotency-Key and surfaces the error envelope', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({
        error: { code: 'IDEMPOTENCY_KEY_REUSED', message: 'Idempotency key reused' },
      }), { status: 409 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const body = {
      rows: [{ date: '2026-09-01', description: 'Coop', amount: -12.4, currency: 'EUR', category: 'Groceries' }],
      statement_currency: 'EUR',
    };
    const client = createApiClient('http://127.0.0.1:9000');
    await expect(client.applyImport(body, 'csrf', 'import-1')).rejects.toMatchObject({
      status: 409, message: 'Idempotency key reused',
    });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://127.0.0.1:9000/api/web/v1/activity/import/apply');
    expect(init).toMatchObject({ method: 'POST', credentials: 'include' });
    expect(init.headers).toMatchObject({
      'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf', 'Idempotency-Key': 'import-1',
    });
    expect(JSON.parse(String(init.body))).toEqual(body);
  });

  it('saves receipt items with CSRF and the required Idempotency-Key', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({
        changed: true, revision: 3, affected_ids: ['expense-3'], message: 'Saved 1 items from this receipt.',
      }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const body = {
      items: [{ description: 'Milk', amount: 3.5, currency: 'EUR', category: 'Groceries' }],
      source_total: 3.5, override_total_mismatch: false,
    };
    await createApiClient('http://127.0.0.1:9000').saveReceiptItems(body, 'csrf', 'receipt-1');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://127.0.0.1:9000/api/web/v1/activity/receipts/items');
    expect(init.headers).toMatchObject({
      'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf', 'Idempotency-Key': 'receipt-1',
    });
    expect(JSON.parse(String(init.body))).toEqual(body);
  });

  it('requests home charts for a period and surfaces the PERIOD_INVALID envelope', async () => {
    const charts = {
      period: { start: '2026-09-01', end_exclusive: '2026-10-01' },
      savings_target_pct: 10, savings_goal_pct: 20,
      sparklines: { income: [1, 2], expenses: [3] },
      category_totals: [{ category: 'Groceries', amount_eur: 12.5 }],
      budget_vs_actual: [], monthly_trend: [], savings_balance: [], allocation: [], top_expenses: [],
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(charts), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        error: { code: 'PERIOD_INVALID', message: 'Unknown period 2026-13' },
      }), { status: 422 }));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');

    const result = await client.homeCharts();
    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:9000/api/web/v1/home/charts?period=current');
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: 'include' });
    expect(result.category_totals).toEqual([{ category: 'Groceries', amount_eur: 12.5 }]);

    await expect(client.homeCharts('2026-13')).rejects.toMatchObject({
      status: 422, message: 'Unknown period 2026-13',
    });
    expect(fetchMock.mock.calls[1][0]).toBe('http://127.0.0.1:9000/api/web/v1/home/charts?period=2026-13');
  });

  it('requests categorization suggestions with an encoded description', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({
        description: 'Coop AG', source: 'keyword', category: 'Groceries', subcategory: '',
        confidence: 1, subcategory_source: null, subcategory_confidence: null, model_version: null,
      }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    await createApiClient('http://127.0.0.1:9000').suggestCategory('Coop AG');
    expect(fetchMock.mock.calls[0][0]).toBe(
      'http://127.0.0.1:9000/api/web/v1/activity/categorization/suggest?description=Coop%20AG',
    );
  });

  it('sends the household mutations to their pinned endpoints (Wave 5G-G2)', async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({
        changed: true, revision: null, affected_ids: ['1'],
        undo_token: null, message: 'ok.', invite_code: 'AB12CD34',
      }), { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    await client.createHousehold({ name: 'The Smiths' }, 'csrf', 'hh-1');
    await client.joinHousehold({ invite_code: 'AB12CD34' }, 'csrf', 'hh-2');
    await client.leaveHousehold('csrf', 'hh-3');
    await client.kickHouseholdMember(8, 'csrf', 'hh-4');
    await client.saveHouseholdSharePrefs({ prefs: { budgets: 'visible' } }, 'csrf', 'hh-5');
    await client.regenerateHouseholdInvite('csrf', 'hh-6');
    const [create, join, leave, kick, prefs, regen] = fetchMock.mock.calls;
    expect(create[0]).toBe('http://127.0.0.1:9000/api/web/v1/household');
    expect(join[0]).toBe('http://127.0.0.1:9000/api/web/v1/household/join');
    expect(leave[0]).toBe('http://127.0.0.1:9000/api/web/v1/household/leave');
    expect(kick[0]).toBe('http://127.0.0.1:9000/api/web/v1/household/members/8/kick');
    expect(prefs[0]).toBe('http://127.0.0.1:9000/api/web/v1/household/share-prefs');
    expect(regen[0]).toBe('http://127.0.0.1:9000/api/web/v1/household/invite/regenerate');
    expect(JSON.parse(String(create[1].body))).toEqual({ name: 'The Smiths' });
    expect(JSON.parse(String(join[1].body))).toEqual({ invite_code: 'AB12CD34' });
    expect(JSON.parse(String(prefs[1].body))).toEqual({ prefs: { budgets: 'visible' } });
    for (const call of fetchMock.mock.calls) {
      expect(call[1]).toMatchObject({ method: 'POST', credentials: 'include' });
      expect(call[1].headers).toMatchObject({
        'X-CSRF-Token': 'csrf', 'Content-Type': 'application/json',
      });
      expect((call[1].headers as Record<string, string>)['Idempotency-Key']).toBeTruthy();
    }
    expect(JSON.parse(String(leave[1].body))).toEqual({});
    expect(JSON.parse(String(kick[1].body))).toEqual({});
    expect(JSON.parse(String(regen[1].body))).toEqual({});
  });

  it('sends the Settings calls to their pinned endpoints (Wave 5G-G3)', async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({
        changed: true, revision: 5, affected_ids: ['1'],
        undo_token: null, message: 'ok.',
      }), { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    await client.settings();
    await client.updateSettings(
      { currency: 'USD', rates: { USD: 1.09 }, display_name: 'Prim' },
      'csrf', 'rev-1', 'set-1');
    await client.refreshRates('csrf', 'rate-1');
    const [read, update, refresh] = fetchMock.mock.calls;
    expect(read[0]).toBe('http://127.0.0.1:9000/api/web/v1/settings');
    expect(read[1]).toMatchObject({ credentials: 'include' });
    expect(update[0]).toBe('http://127.0.0.1:9000/api/web/v1/settings');
    expect(update[1]).toMatchObject({ method: 'PATCH', credentials: 'include' });
    expect(update[1].headers).toMatchObject({
      'X-CSRF-Token': 'csrf', 'Content-Type': 'application/json',
    });
    expect((update[1].headers as Record<string, string>)['Idempotency-Key']).toBe('set-1');
    expect(JSON.parse(String(update[1].body))).toEqual({
      currency: 'USD', rates: { USD: 1.09 }, display_name: 'Prim',
    });
    expect(refresh[0]).toBe('http://127.0.0.1:9000/api/web/v1/settings/rates/refresh');
    expect(refresh[1]).toMatchObject({ method: 'POST', credentials: 'include' });
    expect(refresh[1].headers).toMatchObject({ 'X-CSRF-Token': 'csrf' });
    expect((refresh[1].headers as Record<string, string>)['Idempotency-Key']).toBe('rate-1');
    expect(JSON.parse(String(refresh[1].body))).toEqual({});
  });

  it('reads the Rewards surface from its pinned endpoint (Wave 5G-G5)', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({
        as_of: '2026-10-04',
        fun_money: { spent_eur: 0, allowance_eur: 0, bonus_eur: 0, progress_ratio: 0 },
        streak: 0, best_streak: 0,
        milestones: { catalog_total: 42, earned_count: 0, earned: [], next_hint: null },
        badges: [], recent_unlocks: [], custom_milestones: [],
      }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const rewards = await createApiClient('http://127.0.0.1:9000').rewards();
    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:9000/api/web/v1/rewards');
    // READ-ONLY: a plain cookie-authenticated GET, no CSRF/idempotency traffic
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: 'include' });
    expect(fetchMock.mock.calls[0][1]).not.toHaveProperty('method');
    expect((fetchMock.mock.calls[0][1].headers as Record<string, string> | undefined)?.['X-CSRF-Token']).toBeUndefined();
    expect(rewards.milestones.catalog_total).toBe(42);
  });

  it('sends the ML-model calls to their pinned endpoints (Wave 8-A)', async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({
        models: [], active_model_id: null,
        status_line: 'Keyword rules only — 10 more labelled expenses until a candidate can train (then activate it above).',
        labelled_count: 0,
      }), { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    const read = await client.mlModels();
    await client.activateMlModel(11, 3, 'csrf', 'ml-1');
    await client.deactivateMlModel(11, 0, 'csrf');
    await client.discardMlModel(12, 5, 'csrf', 'ml-2');
    const [get, activate, deactivate, discard] = fetchMock.mock.calls;
    // ids are ml_models ROW ids and travel URL-encoded-safe in paths
    expect(get[0]).toBe('http://127.0.0.1:9000/api/web/v1/ml/models');
    expect(get[1]).toMatchObject({ credentials: 'include' });
    expect(read.active_model_id).toBeNull();
    expect(read.labelled_count).toBe(0);
    expect(activate[0]).toBe('http://127.0.0.1:9000/api/web/v1/ml/models/11/activate');
    expect(activate[1]).toMatchObject({
      method: 'POST', credentials: 'include',
      headers: {
        'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf',
        'Idempotency-Key': 'ml-1', 'If-Match': '3',
      },
    });
    expect(JSON.parse(String(activate[1].body))).toEqual({}); // empty marker
    expect(deactivate[0]).toBe('http://127.0.0.1:9000/api/web/v1/ml/models/11/deactivate');
    expect(deactivate[1]).toMatchObject({ method: 'POST', credentials: 'include' });
    expect((deactivate[1].headers as Record<string, string>)['Idempotency-Key']).toBeUndefined();
    expect((deactivate[1].headers as Record<string, string>)['If-Match']).toBe('0');
    expect(JSON.parse(String(deactivate[1].body))).toEqual({});
    expect(discard[0]).toBe('http://127.0.0.1:9000/api/web/v1/ml/models/12/discard');
    expect(discard[1]).toMatchObject({ method: 'POST', credentials: 'include' });
    expect((discard[1].headers as Record<string, string>)['Idempotency-Key']).toBe('ml-2');
    expect((discard[1].headers as Record<string, string>)['If-Match']).toBe('5');
    expect(JSON.parse(String(discard[1].body))).toEqual({});
  });

  it('sends the AI-settings calls to their pinned endpoints (Wave 8-B)', async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({
        ai_provider: 'none', ai_api_kind: null, ai_api_base: null,
        ai_api_model: null, ai_local_model: null, ai_local_gpu_layers: -1,
        api_key_set: false,
        ai_local_runtime_ready: null, ai_local_runtime_diagnostic: null,
        revision: 'rev-1',
      }), { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    const view = await client.aiSettings();
    await client.updateAiSettings({
      ai_provider: 'api', ai_api_kind: 'gemini',
      ai_api_base: 'https://example.com/v1', ai_api_model: 'gemini-2.0-flash',
      ai_api_key: 'sk-secret-value',
    }, 'csrf', view.revision, 'ai-1');
    // blank/omitted key = keep the stored key (the legacy form contract)
    await client.updateAiSettings({ ai_provider: 'local', ai_local_gpu_layers: 0 }, 'csrf', 'rev-2');
    await client.testAiSummary('csrf', 'ai-2');
    await client.testAiSummary('csrf');
    const [get, keyed, keyless, testKeyed, testKeyless] = fetchMock.mock.calls;
    expect(get[0]).toBe('http://127.0.0.1:9000/api/web/v1/settings/ai');
    expect(get[1]).toMatchObject({ credentials: 'include' });
    expect(view.api_key_set).toBe(false);
    expect(keyed[0]).toBe('http://127.0.0.1:9000/api/web/v1/settings/ai');
    expect(keyed[1]).toMatchObject({
      method: 'PATCH', credentials: 'include',
      headers: {
        'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf',
        'If-Match': 'rev-1', 'Idempotency-Key': 'ai-1',
      },
      body: JSON.stringify({
        ai_provider: 'api', ai_api_kind: 'gemini',
        ai_api_base: 'https://example.com/v1', ai_api_model: 'gemini-2.0-flash',
        ai_api_key: 'sk-secret-value',
      }),
    });
    expect(keyless[0]).toBe('http://127.0.0.1:9000/api/web/v1/settings/ai');
    expect(keyless[1]).toMatchObject({ method: 'PATCH' });
    expect((keyless[1].headers as Record<string, string>)['Idempotency-Key']).toBeUndefined();
    expect(JSON.parse(String(keyless[1].body))).toEqual({
      ai_provider: 'local', ai_local_gpu_layers: 0,
    });
    expect(testKeyed[0]).toBe('http://127.0.0.1:9000/api/web/v1/settings/ai/test-summary');
    expect(testKeyed[1]).toMatchObject({
      method: 'POST', credentials: 'include',
      headers: {
        'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf',
        'Idempotency-Key': 'ai-2',
      },
      body: JSON.stringify({}),   // empty marker: runs against the saved settings
    });
    expect((testKeyless[1].headers as Record<string, string>)['Idempotency-Key']).toBeUndefined();
  });

  it('sends the Ask calls to their pinned endpoints (Wave 8-C)', async () => {
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      const body = String(url).endsWith('/ask/apply')
        ? { applied: true, requires_confirmation: false, threshold_eur: null,
            revision: 9, affected_ids: ['2026-10:Dining Out'] }
        : { answer: 'Total €50.00 [aggregate_spending].', tool_calls: [],
            proposal: null, error: null, requires_local_model: false };
      return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
    });
    vi.stubGlobal('fetch', fetchMock);
    const client = createApiClient('http://127.0.0.1:9000');
    const answer = await client.ask('How much did I spend this month?', 'csrf');
    const proposal = {
      type: 'budget_change', category: 'Dining Out', amount_eur: 350,
      year: 2026, month: 10, confirmed: true,
    };
    const applied = await client.applyAskProposal(proposal, 'csrf', 'rev-1', 'ask-1');
    await client.applyAskProposal({ ...proposal, confirmed: true }, 'csrf', 'rev-1');
    const [ask, keyedApply, keylessApply] = fetchMock.mock.calls;
    expect(ask[0]).toBe('http://127.0.0.1:9000/api/web/v1/ask');
    expect(ask[1]).toMatchObject({
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf' },
      body: JSON.stringify({ question: 'How much did I spend this month?', history: [] }),
    });
    expect(answer.requires_local_model).toBe(false);
    expect(keyedApply[0]).toBe('http://127.0.0.1:9000/api/web/v1/ask/apply');
    expect(keyedApply[1]).toMatchObject({
      method: 'POST', credentials: 'include',
      headers: {
        'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf',
        'If-Match': 'rev-1', 'Idempotency-Key': 'ask-1',
      },
      body: JSON.stringify(proposal),
    });
    expect(applied.applied).toBe(true);
    expect(keylessApply[0]).toBe('http://127.0.0.1:9000/api/web/v1/ask/apply');
    expect((keylessApply[1].headers as Record<string, string>)['Idempotency-Key']).toBeUndefined();
  });
});
