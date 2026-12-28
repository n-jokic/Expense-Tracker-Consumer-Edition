import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import { DonutChart } from '../components/charts';
import {
  createOperationKeys, withOperationKey,
  type ApiClient, type HouseholdResponse, type ShareLevel,
} from '../api/client';
import { fromEur } from './money';

// Legacy parity (app_pages/household.py): expenses are the ledger itself and
// always stay editable — only the other areas are configurable.
const SHARE_AREAS = ['budgets', 'income', 'loans'] as const;
const SHARE_LEVELS: ShareLevel[] = ['hidden', 'visible', 'editable'];
const LEVEL_LABELS: Record<string, string> = {
  hidden: 'Hidden', visible: 'Visible', editable: 'Visible + editable',
};
const AREA_LABELS: Record<string, string> = {
  budgets: 'Budgets', income: 'Income', loans: 'Loans',
};

export function HouseholdPage({ client, live, csrfToken }: {
  client: ApiClient;
  live: boolean;
  csrfToken: string | null;
}) {
  const [data, setData] = useState<HouseholdResponse | null>(null);
  const [viewerId, setViewerId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const [busyScope, setBusyScope] = useState<string | null>(null);
  const [confirmLeave, setConfirmLeave] = useState(false);
  const [createName, setCreateName] = useState('');
  const [joinCode, setJoinCode] = useState('');
  const [prefsDraft, setPrefsDraft] = useState<Record<string, string>>({});
  const operationKeys = useMemo(() => createOperationKeys('household'), []);

  function operationKey(scope: string) {
    return operationKeys.key(scope);
  }

  function releaseOperationKey(scope: string) {
    operationKeys.release(scope);
  }

  function busy(scope: string) {
    return busyScope === scope;
  }

  // Refreshers never reject: a failed reload after a successful mutation
  // must not surface as "could not save" (PlanPage convention).
  async function refresh() {
    try {
      const [household, me] = await Promise.all([client.household(), client.me()]);
      setData(household);
      const id = (me as { id?: unknown }).id;
      setViewerId(typeof id === 'number' ? id : null);
      setPrefsDraft({});
      setError(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load Household');
    }
  }

  useEffect(() => {
    if (!live) return;
    void refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, live]);

  async function runMutation(scope: string, action: () => Promise<void>) {
    if (!csrfToken) return;
    setBusyScope(scope);
    setFormError(null);
    setSavedMessage(null);
    try {
      await withOperationKey(operationKeys, scope, action);
      releaseOperationKey(scope);
    } catch (reason) {
      // Server guard messages surface verbatim (exact legacy wording).
      setFormError(reason instanceof Error ? reason.message : 'The operation failed.');
    } finally {
      setBusyScope(null);
    }
  }

  async function submitCreate(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !createName.trim() || busy('create')) return;
    const name = createName.trim();
    await runMutation('create', async () => {
      const result = await client.createHousehold(
        { name }, csrfToken as string, operationKey('create'));
      setSavedMessage(result.message || 'Household created!');
      setCreateName('');
      await refresh();
    });
  }

  async function submitJoin(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !joinCode.trim() || busy('join')) return;
    const code = joinCode.trim();
    await runMutation('join', async () => {
      const result = await client.joinHousehold(
        { invite_code: code }, csrfToken as string, operationKey('join'));
      setSavedMessage(result.message || 'Joined household!');
      setJoinCode('');
      await refresh();
    });
  }

  async function leaveHousehold() {
    if (!csrfToken || busy('leave')) return;
    await runMutation('leave', async () => {
      const result = await client.leaveHousehold(
        csrfToken as string, operationKey('leave'));
      setSavedMessage(result.message || 'You left the household.');
      setConfirmLeave(false);
      await refresh();
    });
  }

  async function kickMember(memberId: number) {
    if (!csrfToken || busy(`kick:${memberId}`)) return;
    await runMutation(`kick:${memberId}`, async () => {
      const result = await client.kickHouseholdMember(
        memberId, csrfToken as string, operationKey(`kick:${memberId}`));
      setSavedMessage(result.message || 'Member removed from the household.');
      await refresh();
    });
  }

  async function saveSharePrefs() {
    if (!csrfToken || busy('share-prefs')) return;
    const household = data?.household;
    if (!household) return;
    // Legacy parity: only CHANGED areas are sent (app_pages/household.py).
    const changed: Record<string, string> = {};
    for (const area of SHARE_AREAS) {
      const next = prefsDraft[area];
      const current = household.share_prefs[area] || 'hidden';
      if (next !== undefined && next !== current) changed[area] = next;
    }
    await runMutation('share-prefs', async () => {
      const result = await client.saveHouseholdSharePrefs(
        { prefs: changed }, csrfToken as string, operationKey('share-prefs'));
      setSavedMessage(result.message || 'Sharing updated for everyone.');
      await refresh();
    });
  }

  async function regenerateInvite() {
    if (!csrfToken || busy('invite-regenerate')) return;
    await runMutation('invite-regenerate', async () => {
      const result = await client.regenerateHouseholdInvite(
        csrfToken as string, operationKey('invite-regenerate'));
      setSavedMessage(result.message || 'Invite code rotated — the old one no longer works.');
      await refresh();
    });
  }

  if (!live) return <main className="page" id="main-content"><h1>Household</h1><EmptyState message="Household is ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!data) return <main className="page" id="main-content"><LoadingState message="Loading household…" /></main>;

  const household = data.household;

  if (!household) {
    return (
      <main className="page" id="main-content">
        <h1>Household</h1>
        <EmptyState message="You are not part of a household yet." />
        {formError && <p role="alert" aria-label={formError}>{formError}</p>}
        {savedMessage && <p role="status" aria-label={savedMessage}>{savedMessage}</p>}
        <section className="panel" aria-labelledby="create-household-heading">
          <h2 id="create-household-heading">Create household</h2>
          <form className="activity-form" onSubmit={submitCreate}>
            <label htmlFor="hh-create-name">Household name</label>
            <input id="hh-create-name" value={createName} placeholder="e.g. The Smiths"
                   onChange={(event) => setCreateName(event.target.value)} />
            <button type="submit" disabled={!csrfToken || !createName.trim() || busy('create')}>Create household</button>
          </form>
        </section>
        <section className="panel" aria-labelledby="join-household-heading">
          <h2 id="join-household-heading">Join existing</h2>
          <form className="activity-form" onSubmit={submitJoin}>
            <label htmlFor="hh-join-code">Invite code</label>
            <input id="hh-join-code" value={joinCode} placeholder="e.g. AB12CD34"
                   onChange={(event) => setJoinCode(event.target.value)} />
            <button type="submit" disabled={!csrfToken || !joinCode.trim() || busy('join')}>Join household</button>
          </form>
        </section>
      </main>
    );
  }

  const isOwner = viewerId !== null && household.owner_id === viewerId;
  const prefsChanged = SHARE_AREAS.some((area) => {
    const next = prefsDraft[area];
    return next !== undefined && next !== (household.share_prefs[area] || 'hidden');
  });

  return (
    <main className="page" id="main-content">
      <h1>{household.name}</h1>
      <p className="muted">Household membership</p>
      {formError && <p role="alert" aria-label={formError}>{formError}</p>}
      {savedMessage && <p role="status" aria-label={savedMessage}>{savedMessage}</p>}
      <div className="masonry">
      <section className="panel" aria-labelledby="household-members-heading">
        <h2 id="household-members-heading">Members</h2>
        {household.members.map((member) => {
          const ownerTag = household.owner_id === member.id ? ' · owner' : '';
          const kickable = isOwner && viewerId !== member.id;
          return (
            <p className="activity-row" key={member.id}>
              <span>{member.display_name}{ownerTag}</span>
              <small className="muted">{viewerId === member.id ? 'You' : 'Member'}</small>
              {kickable && (
                <button type="button" aria-label={`Remove ${member.display_name}`}
                        disabled={busy(`kick:${member.id}`)}
                        onClick={() => void kickMember(member.id)}>Remove</button>
              )}
            </p>
          );
        })}
      </section>
      <section className="panel" aria-labelledby="combined-heading">
        <h2 id="combined-heading">Combined expenses</h2>
        <p className="muted">All expenses of the current members. When someone leaves, their expenses go with them.</p>
        {household.spending_by_category.length === 0 ? <EmptyState message="No household expenses yet. Log some and they show up here." /> : (
          <>
            <DonutChart
              ariaLabel={`Combined expenses: ${household.spending_by_category.map((row) => `${row.category} ${fromEur(row.amount_eur)}`).join('; ')}`}
              slices={household.spending_by_category.map((row) => ({ label: row.category, value: row.amount_eur }))}
            />
            <h3>Spending by member</h3>
            {household.spending_by_member.map((row) => (
              <p className="activity-row" key={row.member_id}>
                <span>{household.members.find((member) => member.id === row.member_id)?.display_name}</span>
                <strong>{fromEur(row.amount_eur)}</strong>
              </p>
            ))}
          </>
        )}
      </section>
      <section className="panel" aria-labelledby="share-prefs-heading">
        <h2 id="share-prefs-heading">What members can see</h2>
        <p className="muted">Expenses: shared (always editable)</p>
        {isOwner ? SHARE_AREAS.map((area) => {
          const current = household.share_prefs[area] || 'hidden';
          const value = prefsDraft[area] ?? current;
          return (
            <p className="activity-row" key={area}>
              <label htmlFor={`hh-share-${area}`}>{AREA_LABELS[area]}</label>
              <select id={`hh-share-${area}`} value={value}
                      onChange={(event) => setPrefsDraft((draft) => ({ ...draft, [area]: event.target.value }))}>
                {SHARE_LEVELS.map((level) => <option key={level} value={level}>{LEVEL_LABELS[level]}</option>)}
              </select>
            </p>
          );
        }) : SHARE_AREAS.map((area) => (
          <p className="activity-row" key={area}>
            <span>{AREA_LABELS[area]}</span>
            <small className="muted">{LEVEL_LABELS[household.share_prefs[area] || 'hidden']}</small>
          </p>
        ))}
        {isOwner && (
          <button type="button" onClick={() => void saveSharePrefs()}
                  disabled={!csrfToken || busy('share-prefs') || !prefsChanged}>Save sharing settings</button>
        )}
      </section>
      <section className="panel" aria-labelledby="invite-code-heading">
        <h2 id="invite-code-heading">Invite code</h2>
        <p><code>{household.invite_code}</code></p>
        <p className="muted">Share this code — members join with it.</p>
        <button type="button" onClick={() => void regenerateInvite()}
                disabled={!csrfToken || busy('invite-regenerate')}>Regenerate invite code</button>
      </section>
      <section className="panel" aria-labelledby="leave-household-heading">
        <h2 id="leave-household-heading" className="muted">Membership</h2>
        {confirmLeave ? (
          <p>
            <span>Are you sure you want to leave this household?</span>
            <button type="button" onClick={() => void leaveHousehold()}
                    disabled={!csrfToken || busy('leave')}>Confirm leave</button>
            <button type="button" onClick={() => setConfirmLeave(false)}>Cancel</button>
          </p>
        ) : (
          <button type="button" onClick={() => setConfirmLeave(true)}>Leave household</button>
        )}
      </section>
      </div>
    </main>
  );
}
