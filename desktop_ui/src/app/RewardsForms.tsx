import { useState, type FormEvent } from 'react';
import type { FunMoneyBlock, RewardsResponse } from '../api/client';

/** The parent gives this form a new `key` after each save or conflict, so it
 * always starts from the stored values. */
export function FunMoneyForm({ funMoney, disabled, onSave }: {
  funMoney: FunMoneyBlock;
  disabled: boolean;
  onSave: (body: { amount_eur: number; categories: string[] }) => void;
}) {
  const [amount, setAmount] = useState(String(funMoney.base_eur));
  const [chosen, setChosen] = useState(funMoney.categories);

  function save(event: FormEvent) {
    event.preventDefault();
    onSave({ amount_eur: Number(amount), categories: chosen });
  }

  return (
    <form className="state-card activity-form" aria-label="Edit fun money" onSubmit={save}>
      <label htmlFor="fun-amount">Monthly fun money (EUR)</label>
      <input id="fun-amount" type="number" min={0} max={1000000} step="0.01" required value={amount}
             onChange={(event) => setAmount(event.target.value)} />
      <fieldset>
        <legend>Categories in the fun pool</legend>
        {funMoney.category_options.map((name) => (
          <label key={name}><input type="checkbox" checked={chosen.includes(name)}
            onChange={(event) => setChosen(event.target.checked ? [...chosen, name] : chosen.filter((item) => item !== name))} /> {name}</label>
        ))}
      </fieldset>
      <button type="submit" disabled={disabled || chosen.length === 0}>Save fun money</button>
    </form>
  );
}

export function MilestoneForm({ metrics, disabled, onAdd }: {
  metrics: RewardsResponse['metrics'];
  disabled: boolean;
  onAdd: (body: { title: string; metric: string; target: number; reward_eur: number }) => Promise<boolean>;
}) {
  const [title, setTitle] = useState('');
  const [metric, setMetric] = useState(metrics[0]?.id ?? '');
  const [target, setTarget] = useState('100');
  const [reward, setReward] = useState('20');

  async function add(event: FormEvent) {
    event.preventDefault();
    if (await onAdd({ title: title.trim(), metric, target: Number(target), reward_eur: Number(reward) })) setTitle('');
  }

  return (
    <form className="state-card activity-form" aria-label="Add milestone" onSubmit={add}>
      <label htmlFor="milestone-title">Name</label>
      <input id="milestone-title" value={title} maxLength={200} required placeholder="Save €500"
             onChange={(event) => setTitle(event.target.value)} />
      <label htmlFor="milestone-metric">What to measure</label>
      <select id="milestone-metric" value={metric} onChange={(event) => setMetric(event.target.value)}>
        {metrics.map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
      </select>
      <label htmlFor="milestone-target">Target</label>
      <input id="milestone-target" type="number" min={0.01} step="0.01" required value={target}
             onChange={(event) => setTarget(event.target.value)} />
      <label htmlFor="milestone-reward">Reward (EUR fun money)</label>
      <input id="milestone-reward" type="number" min={0} max={1000000} step="0.01" required value={reward}
             onChange={(event) => setReward(event.target.value)} />
      <button type="submit" disabled={disabled || !title.trim()}>Create milestone</button>
    </form>
  );
}
