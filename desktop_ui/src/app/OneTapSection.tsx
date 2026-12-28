import { useEffect, useState, type FormEvent } from 'react';
import { ErrorState } from '../components/States';
import type { ApiClient, HomePresets, OneTapPreset } from '../api/client';
import { usePlanActions } from './planActions';

function PresetEditor({ data, disabled, onSave, onCancel }: {
  data: HomePresets;
  disabled: boolean;
  onSave: (presets: OneTapPreset[]) => void;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState(data.presets);

  function edit(id: string, values: Partial<OneTapPreset>) {
    setDraft((current) => current.map((item) => item.id === id ? { ...item, ...values } : item));
  }

  function add() {
    setDraft((current) => [...current, {
      id: crypto.randomUUID(), label: '', amount: 1, currency: 'EUR',
      category: Object.keys(data.categories)[0], subcategory: '', description: '',
    }]);
  }

  function save(event: FormEvent) {
    event.preventDefault();
    // A new button logs its label as the description.
    onSave(draft.map((item) => ({ ...item, label: item.label.trim(), description: item.description || item.label.trim() })));
  }

  return (
    <form className="state-card" aria-label="Edit buttons" onSubmit={save}>
      {draft.map((item, index) => (
        <fieldset className="inline-form" key={item.id} aria-label={`Button ${index + 1}`}>
          <input aria-label="Label" required maxLength={60} value={item.label} onChange={(event) => edit(item.id, { label: event.target.value })} />
          <input aria-label="Amount" type="number" min={0} max={1000000} step="0.01" required value={item.amount}
            onChange={(event) => edit(item.id, { amount: Number(event.target.value) })} />
          <select aria-label="Currency" value={item.currency} onChange={(event) => edit(item.id, { currency: event.target.value })}>
            {data.currencies.map((currency) => <option key={currency}>{currency}</option>)}
          </select>
          <select aria-label="Category" value={item.category} onChange={(event) => edit(item.id, { category: event.target.value, subcategory: '' })}>
            {Object.keys(data.categories).map((category) => <option key={category}>{category}</option>)}
          </select>
          <select aria-label="Subcategory" value={item.subcategory} onChange={(event) => edit(item.id, { subcategory: event.target.value })}>
            <option value="">—</option>
            {(data.categories[item.category] ?? []).map((name) => <option key={name}>{name}</option>)}
          </select>
          <button type="button" aria-label={`Remove button ${index + 1}`} onClick={() => setDraft((current) => current.filter((other) => other.id !== item.id))}>Remove</button>
        </fieldset>
      ))}
      <p className="muted">Amounts are in the currency of the row. Without any button, the three defaults come back.</p>
      <div className="activity-actions">
        <button type="button" onClick={add}>Add button</button>
        <button type="submit" disabled={disabled}>Save buttons</button>
        <button type="button" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

export function OneTapSection({ client, csrfToken, onLogged }: {
  client: ApiClient;
  csrfToken: string | null;
  onLogged: () => void;
}) {
  const [data, setData] = useState<HomePresets | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [adjusting, setAdjusting] = useState<{ id: string; amount: string } | null>(null);

  async function reload() {
    try {
      setData(await client.homePresets());
      setLoadError(null);
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : 'Could not load the buttons');
    }
  }

  const { busy, error, message, run } = usePlanActions('one-tap', reload);
  useEffect(() => { void reload(); }, [client]);

  async function log(preset: OneTapPreset, amount?: number) {
    if (!csrfToken) return;
    // A new amount is a new request, so it needs its own retry key.
    const result = await run(`log:${preset.id}:${amount ?? ''}`, (key) => client.logPreset(preset.id, amount, csrfToken, key));
    if (result === 'saved') {
      setAdjusting(null);
      onLogged();
    }
  }

  const adjusted = data?.presets.find((preset) => preset.id === adjusting?.id);
  return (
    <section aria-label="One-tap logging">
      <h2>One-tap logging</h2>
      {(loadError || error) && <ErrorState message={(loadError || error) as string} />}
      {message && <p role="status">{message}</p>}
      {data && (editing ? (
        <PresetEditor data={data} disabled={!csrfToken || busy} onCancel={() => setEditing(false)}
          onSave={async (presets) => {
            if (!csrfToken) return;
            if (await run('save', (key) => client.savePresets(presets, csrfToken, data.revision, key)) !== 'failed') setEditing(false);
          }} />
      ) : (
        <>
          <div className="activity-actions">
            {data.presets.map((preset) => (
              <span key={preset.id}>
                <button type="button" disabled={!csrfToken || busy || preset.amount <= 0} onClick={() => void log(preset)}>
                  {`${preset.label} · ${preset.amount.toFixed(2)} ${preset.currency}`}
                </button>
                <button type="button" aria-label={`Change the amount of ${preset.label} once`} disabled={busy}
                  onClick={() => setAdjusting({ id: preset.id, amount: String(preset.amount) })}>✎</button>
              </span>
            ))}
            <button type="button" onClick={() => { setAdjusting(null); setEditing(true); }}>Edit buttons</button>
          </div>
          {adjusting && adjusted && (
            <form className="inline-form" aria-label={`Log ${adjusted.label}`}
              onSubmit={(event) => { event.preventDefault(); void log(adjusted, Number(adjusting.amount)); }}>
              <label htmlFor="one-tap-amount">{`${adjusted.label} (${adjusted.currency})`}</label>
              <input id="one-tap-amount" type="number" min={0.01} max={1000000} step="0.01" required value={adjusting.amount}
                onChange={(event) => setAdjusting({ ...adjusting, amount: event.target.value })} />
              <button type="submit" disabled={!csrfToken || busy}>Log it</button>
              <button type="button" onClick={() => setAdjusting(null)}>Cancel</button>
            </form>
          )}
        </>
      ))}
    </section>
  );
}
