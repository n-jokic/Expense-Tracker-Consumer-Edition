import { useEffect, useState } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, RewardsResponse } from '../api/client';
import { usePlanActions } from './planActions';
import { FunMoneyForm, MilestoneForm } from './RewardsForms';
import { fromEur } from './money';

// Legacy rewards page parity (app_pages/rewards.py): fun-money
// band with progress, streak metrics, the badge wall (earned dates + locked
// progress hints), recent unlocks, the next-milestone hint, and the user's
// custom milestones with their live metric values. Opening the page first
// awards what was reached, as every legacy page run does.
export function RewardsPage({ client, live, csrfToken }: { client: ApiClient; live: boolean; csrfToken: string | null }) {
  const [rewards, setRewards] = useState<RewardsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [awarded, setAwarded] = useState<Array<{ title: string; icon: string; reward_eur: number }>>([]);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [formVersion, setFormVersion] = useState(0);

  async function reload() {
    try {
      setRewards(await client.rewards());
      setError(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load your rewards');
    }
  }

  const { busy, error: actionError, message, run } = usePlanActions('rewards', reload);

  useEffect(() => {
    if (!live) return;
    void (async () => {
      if (csrfToken) {
        try {
          const result = await client.checkRewards(csrfToken);
          if (result.awarded.length > 0) setAwarded(result.awarded);
        } catch { /* the page still shows what was awarded before */ }
      }
      await reload();
    })();
  }, [client, live, csrfToken]);

  if (!live) return <main className="page" id="main-content"><h1>Rewards</h1><EmptyState message="Rewards are ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!rewards) return <main className="page" id="main-content"><LoadingState message="Loading your rewards…" /></main>;

  const earnedBadges = rewards.badges.filter((badge) => badge.earned);
  const lockedBadges = rewards.badges.filter((badge) => !badge.earned);

  return (
    <main className="page" id="main-content">
      <h1>Rewards</h1>
      <p className="muted">Turn consistent money habits into milestones, badges, and fun-money bonuses.</p>
      {awarded.length > 0 && (
        <p className="state-card" role="status">
          {`Unlocked: ${awarded.map((item) => `${item.icon} ${item.title}`).join(', ')}`}
          {awarded.some((item) => item.reward_eur > 0) && ` · +${fromEur(awarded.reduce((sum, item) => sum + item.reward_eur, 0))} fun money next month`}
        </p>
      )}
      {actionError && <ErrorState message={actionError} />}
      {message && <p className="state-card" role="status">{message}</p>}

      <div className="masonry">
      <section className="panel" aria-labelledby="fun-money-heading">
        <h2 id="fun-money-heading">Fun money</h2>
        <div className="kpi-grid">
          <section className="state-card">
            <p className="muted">Fun money spent</p>
            <strong className="kpi-value">{fromEur(rewards.fun_money.spent_eur)}</strong>
          </section>
          <section className="state-card">
            <p className="muted">Monthly allowance</p>
            <strong className="kpi-value">{fromEur(rewards.fun_money.allowance_eur)}</strong>
          </section>
          <section className="state-card">
            <p className="muted">Badges earned</p>
            <strong className="kpi-value">{rewards.milestones.earned_count}/{rewards.milestones.catalog_total}</strong>
          </section>
        </div>
        {rewards.fun_money.allowance_eur > 0 ? (
          <p className="muted">
            {`${fromEur(rewards.fun_money.spent_eur)} of ${fromEur(rewards.fun_money.allowance_eur)} (${Math.round(rewards.fun_money.progress_ratio * 100)}%) spent this month${rewards.fun_money.bonus_eur > 0 ? ` · incl. +${fromEur(rewards.fun_money.bonus_eur)} milestone bonus` : ''}`}
          </p>
        ) : (
          <p className="muted">Set your monthly fun-money allowance below to start tracking it.</p>
        )}
        {rewards.fun_money.allowance_eur > 0 && (
          <Progress ratio={rewards.fun_money.progress_ratio} label="Fun money spent this month" />
        )}
        {rewards.fun_money.queued_bonuses.map((bonus) => (
          <p className="muted" key={bonus.month}>{`🎁 Bonus for ${bonus.month}: +${fromEur(bonus.amount_eur)} fun money`}</p>
        ))}
        <details>
          <summary>Change fun money</summary>
          <FunMoneyForm key={`${rewards.fun_money.revision}:${formVersion}`} funMoney={rewards.fun_money} disabled={!csrfToken || busy}
            onSave={async (body) => {
              if (!csrfToken) return;
              const result = await run('fun-money', (key) => client.saveFunMoney(body, csrfToken, rewards.fun_money.revision, key));
              if (result !== 'failed') setFormVersion((version) => version + 1);
            }} />
        </details>
      </section>

      <section className="panel" aria-labelledby="streak-heading">
        <h2 id="streak-heading">Streak</h2>
        <div className="kpi-grid">
          <section className="state-card">
            <p className="muted">Current streak</p>
            <strong className="kpi-value">{`${rewards.streak} day${rewards.streak === 1 ? '' : 's'}`}</strong>
          </section>
          <section className="state-card">
            <p className="muted">Best streak</p>
            <strong className="kpi-value">{`${rewards.best_streak} day${rewards.best_streak === 1 ? '' : 's'}`}</strong>
          </section>
        </div>
        {rewards.milestones.next_hint && <p className="muted">{`💡 ${rewards.milestones.next_hint}`}</p>}
      </section>

      <section className="panel" aria-labelledby="badges-heading">
        <h2 id="badges-heading">{`Badge wall (${rewards.milestones.earned_count}/${rewards.milestones.catalog_total})`}</h2>
        <h3>{`Earned badges (${earnedBadges.length})`}</h3>
        {earnedBadges.length === 0 ? (
          <EmptyState message="No badges unlocked yet — log your first expense to start!" />
        ) : (
          <div aria-label="Earned badges">
            {earnedBadges.map((badge) => (
              <p className="activity-row" key={badge.id}>
                <strong>{`${badge.icon} ${badge.title}`}</strong>
                <span className="muted">{`Earned ${formatDay(badge.earned_at)}${badge.reward_eur > 0 ? ` · +${fromEur(badge.reward_eur)} fun money` : ''}`}</span>
              </p>
            ))}
          </div>
        )}
        <details className="fold">
          <summary>{`Locked badges (${lockedBadges.length})`}</summary>
          <div aria-label="Locked badges">
            {lockedBadges.map((badge) => (
              <p className="activity-row" key={badge.id}>
                <strong>{`🔒 ${badge.title}`}</strong>
                <span className="muted">{`${badge.desc}${badge.progress_hint ? ` · ${badge.progress_hint}` : ''}`}</span>
              </p>
            ))}
          </div>
        </details>
      </section>

      <section className="panel" aria-labelledby="unlocks-heading">
        <h2 id="unlocks-heading">Recent unlocks</h2>
        {rewards.recent_unlocks.length === 0 ? (
          <EmptyState message="No badges unlocked yet — log your first expense to start!" />
        ) : (
          <div aria-label="Recent unlock feed">
            {rewards.recent_unlocks.map((unlock) => (
              <p className="activity-row" key={unlock.id}>
                <span>{`${unlock.icon} ${unlock.title}`}</span>
                <span className="muted">{formatDay(unlock.earned_at)}</span>
              </p>
            ))}
          </div>
        )}
      </section>

      <section className="panel" aria-labelledby="custom-milestones-heading">
        <h2 id="custom-milestones-heading">My milestones</h2>
        <p className="muted">Your own goals with a fun-money reward. Each one is won once, and the reward lands in next month&apos;s fun money.</p>
        <MilestoneForm metrics={rewards.metrics} disabled={!csrfToken || busy}
          onAdd={async (body) => csrfToken !== null
            && await run('milestone-add', (key) => client.addMilestone(body, csrfToken, key)) === 'saved'} />
        {rewards.custom_milestones.length === 0 ? (
          <EmptyState message="No custom milestones yet — create your first above." />
        ) : (
          <div aria-label="Custom milestones">
            {rewards.custom_milestones.map((milestone) => (
              <div className="state-card" key={milestone.id}>
                <strong>{`${milestone.achieved ? '🏁' : '🎯'} ${milestone.title}`}</strong>
                {milestone.achieved ? (
                  <p className="muted">
                    {`${milestone.metric_label}: ${milestone.value.toFixed(1)}/${milestone.target.toFixed(1)} · achieved ${formatDay(milestone.achieved_at)}`}
                  </p>
                ) : (
                  <p className="muted">
                    {`${milestone.metric_label}: ${milestone.value.toFixed(1)}/${milestone.target.toFixed(1)} · +${fromEur(milestone.reward_eur)} fun money`}
                  </p>
                )}
                {/* Legacy parity: an achieved milestone keeps a full bar even
                    if the live metric regresses below target (legacy
                    st.progress coalesces achieved to 1). */}
                <Progress ratio={milestone.achieved ? 1 : milestone.progress} label={`${milestone.title} progress`} />
                {deleting === milestone.id ? (
                  <div className="activity-actions">
                    <button type="button" disabled={!csrfToken || busy} onClick={async () => {
                      if (!csrfToken) return;
                      const result = await run(`milestone-delete:${milestone.id}`,
                        (key) => client.deleteMilestone(milestone.id, csrfToken, milestone.revision, key));
                      if (result !== 'failed') setDeleting(null);
                    }}>Yes, delete {milestone.title}</button>
                    <button type="button" onClick={() => setDeleting(null)}>Cancel</button>
                  </div>
                ) : <button type="button" disabled={busy} aria-label={`Delete ${milestone.title}`} onClick={() => setDeleting(milestone.id)}>Delete</button>}
              </div>
            ))}
          </div>
        )}
      </section>
      </div>
    </main>
  );
}

// Legacy format parity ("Earned 04 Oct 2026"): the date part of the ISO
// timestamp, formatted deterministically (never locale/TZ dependent).
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function formatDay(iso: string | null): string {
  if (!iso) return '?';
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!match) return '?';
  return `${match[3]} ${MONTHS[Number(match[2]) - 1]} ${match[1]}`;
}

function Progress({ ratio, label }: { ratio: number; label: string }) {
  const percent = Math.round(ratio * 100);
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent}
      style={{ background: 'var(--border)', borderRadius: 999, height: 8, overflow: 'hidden' }}
    >
      <div style={{ width: `${percent}%`, background: 'var(--accent)', height: '100%' }} />
    </div>
  );
}
