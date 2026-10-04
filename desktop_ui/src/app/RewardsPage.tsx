import { useEffect, useState } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import type { ApiClient, RewardsResponse } from '../api/client';

// Legacy rewards page parity (app_pages/rewards.py), READ-ONLY: fun-money
// band with progress, streak metrics, the badge wall (earned dates + locked
// progress hints), recent unlocks, the next-milestone hint, and the user's
// custom milestones with their live metric values. The legacy create/delete
// custom-milestone forms are mutations and are deliberately not wired here —
// manage them on the legacy surface until the deferred mutation slice.
export function RewardsPage({ client, live }: { client: ApiClient; live: boolean }) {
  const [rewards, setRewards] = useState<RewardsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!live) return;
    client.rewards()
      .then(setRewards)
      .catch((reason) => setError(reason instanceof Error ? reason.message : 'Could not load your rewards'));
  }, [client, live]);

  if (!live) return <main className="page" id="main-content"><p className="eyebrow">Expense Tracker 2.0</p><h1>Rewards</h1><EmptyState message="Rewards are ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!rewards) return <main className="page" id="main-content"><LoadingState message="Loading your rewards…" /></main>;

  const earnedBadges = rewards.badges.filter((badge) => badge.earned);
  const lockedBadges = rewards.badges.filter((badge) => !badge.earned);

  return (
    <main className="page" id="main-content">
      <p className="eyebrow">Expense Tracker 2.0</p>
      <h1>Rewards</h1>
      <p className="muted">Turn consistent money habits into milestones, badges, and fun-money bonuses.</p>

      <section aria-labelledby="fun-money-heading">
        <h2 id="fun-money-heading">Fun money</h2>
        <div className="kpi-grid">
          <section className="state-card">
            <p className="muted">Fun money spent</p>
            <strong className="kpi-value">€{rewards.fun_money.spent_eur.toFixed(2)}</strong>
          </section>
          <section className="state-card">
            <p className="muted">Monthly allowance</p>
            <strong className="kpi-value">€{rewards.fun_money.allowance_eur.toFixed(2)}</strong>
          </section>
          <section className="state-card">
            <p className="muted">Badges earned</p>
            <strong className="kpi-value">{rewards.milestones.earned_count}/{rewards.milestones.catalog_total}</strong>
          </section>
        </div>
        {rewards.fun_money.allowance_eur > 0 ? (
          <p className="muted">
            {`€${rewards.fun_money.spent_eur.toFixed(2)} of €${rewards.fun_money.allowance_eur.toFixed(2)} (${Math.round(rewards.fun_money.progress_ratio * 100)}%) spent this month${rewards.fun_money.bonus_eur > 0 ? ` · incl. +€${rewards.fun_money.bonus_eur.toFixed(2)} milestone bonus` : ''}`}
          </p>
        ) : (
          <p className="muted">Set your monthly fun-money allowance in Settings to start tracking it.</p>
        )}
        {rewards.fun_money.allowance_eur > 0 && (
          <Progress ratio={rewards.fun_money.progress_ratio} label="Fun money spent this month" />
        )}
      </section>

      <section aria-labelledby="streak-heading">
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

      <section aria-labelledby="badges-heading">
        <h2 id="badges-heading">{`Badge wall (${rewards.milestones.earned_count}/${rewards.milestones.catalog_total})`}</h2>
        <h3>{`Earned badges (${earnedBadges.length})`}</h3>
        {earnedBadges.length === 0 ? (
          <EmptyState message="No badges unlocked yet — log your first expense to start!" />
        ) : (
          <div aria-label="Earned badges">
            {earnedBadges.map((badge) => (
              <p className="state-card" key={badge.id}>
                <strong>{`${badge.icon} ${badge.title}`}</strong>
                <span className="muted">{` · Earned ${formatDay(badge.earned_at)}${badge.reward_eur > 0 ? ` · +€${badge.reward_eur.toFixed(0)} fun money` : ''}`}</span>
              </p>
            ))}
          </div>
        )}
        <h3>{`Locked badges (${lockedBadges.length})`}</h3>
        <div aria-label="Locked badges">
          {lockedBadges.map((badge) => (
            <p className="state-card" key={badge.id}>
              <strong>{`🔒 ${badge.title}`}</strong>
              <span className="muted">{` · ${badge.desc}${badge.progress_hint ? ` · ${badge.progress_hint}` : ''}`}</span>
            </p>
          ))}
        </div>
      </section>

      <section aria-labelledby="unlocks-heading">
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

      <section aria-labelledby="custom-milestones-heading">
        <h2 id="custom-milestones-heading">My milestones</h2>
        <p className="muted">Your own goals with a fun-money reward — created on the legacy Rewards page; the reward lands in next month&apos;s fun money, just like badge rewards.</p>
        {rewards.custom_milestones.length === 0 ? (
          <EmptyState message="No custom milestones yet — create your first on the legacy Rewards page." />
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
                    {`${milestone.metric_label}: ${milestone.value.toFixed(1)}/${milestone.target.toFixed(1)} · +€${milestone.reward_eur.toFixed(0)} fun money`}
                  </p>
                )}
                {/* Legacy parity: an achieved milestone keeps a full bar even
                    if the live metric regresses below target (legacy
                    st.progress coalesces achieved to 1). */}
                <Progress ratio={milestone.achieved ? 1 : milestone.progress} label={`${milestone.title} progress`} />
              </div>
            ))}
          </div>
        )}
      </section>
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
      style={{ background: '#e5e7eb', borderRadius: 999, height: 8, overflow: 'hidden' }}
    >
      <div style={{ width: `${percent}%`, background: '#4f46e5', height: '100%' }} />
    </div>
  );
}
