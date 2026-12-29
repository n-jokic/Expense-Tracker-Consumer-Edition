import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { EmptyState, ErrorState, LoadingState } from '../components/States';
import {
  createOperationKeys, withOperationKey,
  type ApiClient, type TravelResponse, type TravelTrip,
} from '../api/client';
import { TravelOverview } from './TravelOverview';
import { paceLabel, TripDetails } from './TripDetails';
import { fromEur } from './money';

// Legacy new-trip dialog defaults (app_pages/travel.py): start today+30,
// end today+37.
function isoDaysFromToday(days: number): string {
  const value = new Date();
  value.setDate(value.getDate() + days);
  return value.toISOString().slice(0, 10);
}

// Legacy participants input is comma-separated and stripped, empties dropped.
function parseParticipants(text: string): string[] {
  return text.split(',').map((part) => part.trim())
    .filter((part) => part.length > 0);
}

export function TravelPage({ client, live, csrfToken }: {
  client: ApiClient;
  live: boolean;
  csrfToken: string | null;
}) {
  const [travel, setTravel] = useState<TravelResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const [busyScope, setBusyScope] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [openChecklistId, setOpenChecklistId] = useState<string | null>(null);
  const [name, setName] = useState('');
  const [destination, setDestination] = useState('');
  const [startDate, setStartDate] = useState(() => isoDaysFromToday(30));
  const [endDate, setEndDate] = useState(() => isoDaysFromToday(37));
  const [envelope, setEnvelope] = useState('0');
  const [participants, setParticipants] = useState('');
  const [currency, setCurrency] = useState('EUR');
  const [currencies, setCurrencies] = useState(['EUR']);
  const [openDetailsId, setOpenDetailsId] = useState<string | null>(null);
  const [checklistItem, setChecklistItem] = useState('');
  const nameInput = useRef<HTMLInputElement>(null);
  const operationKeys = useMemo(() => createOperationKeys('travel'), []);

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
  // must not surface as "could not save" (HouseholdPage convention).
  async function refresh() {
    try {
      setTravel(await client.travel());
      setError(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load Travel');
    }
  }

  useEffect(() => {
    if (!live) return;
    void refresh();
    client.bootstrap().then((data) => setCurrencies(
      ['EUR', ...Object.keys(data.rates).filter((code) => code !== 'EUR').sort()]))
      .catch(() => undefined);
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
      // The trip changed elsewhere: show its current state.
      if ((reason as { code?: string }).code === 'TRIP_REVISION_CONFLICT') await refresh();
    } finally {
      setBusyScope(null);
    }
  }

  async function submitCreate(event: FormEvent) {
    event.preventDefault();
    if (!csrfToken || !name.trim() || busy('travel-create')) return;
    await runMutation('travel-create', async () => {
      const result = await client.createTrip({
        name: name.trim(),
        destination: destination.trim(),
        start_date: startDate || null,
        end_date: endDate || null,
        envelope_eur: Number(envelope) > 0 ? Number(envelope) : 0,
        dest_currency: currency,
        participants: parseParticipants(participants),
      }, csrfToken as string, operationKey('travel-create'));
      setSavedMessage(result.message || 'Trip created.');
      setName('');
      setDestination('');
      setEnvelope('0');
      setParticipants('');
      setCurrency('EUR');
      setStartDate(isoDaysFromToday(30));
      setEndDate(isoDaysFromToday(37));
      await refresh();
    });
  }

  async function deleteTrip(trip: TravelTrip) {
    if (!csrfToken || busy(`travel-delete:${trip.id}`)) return;
    await runMutation(`travel-delete:${trip.id}`, async () => {
      const result = await client.deleteTrip(
        trip.id, trip.revision, csrfToken as string, operationKey(`travel-delete:${trip.id}`));
      setSavedMessage(result.message || 'Trip deleted.');
      setConfirmDeleteId(null);
      await refresh();
    });
  }

  async function addChecklistItem(trip: TravelTrip) {
    const text = checklistItem.trim();
    if (!csrfToken || !text || busy(`travel-checklist:${trip.id}`)) return;
    await runMutation(`travel-checklist:${trip.id}`, async () => {
      await client.updateTrip(trip.id, {
        checklist: [...trip.checklist, { text, done: false }],
      }, trip.revision, csrfToken as string, operationKey(`travel-checklist:${trip.id}`));
      setChecklistItem('');
      await refresh();
    });
  }

  async function toggleChecklistItem(trip: TravelTrip, index: number) {
    if (!csrfToken || busy(`travel-checklist:${trip.id}`)) return;
    const next = trip.checklist.map((item, position) => position === index
      ? { text: item.text, done: !item.done } : item);
    await runMutation(`travel-checklist:${trip.id}`, async () => {
      await client.updateTrip(trip.id, { checklist: next },
        trip.revision, csrfToken as string, operationKey(`travel-checklist:${trip.id}`));
      await refresh();
    });
  }

  if (!live) return <main className="page" id="main-content"><h1>Travel</h1><EmptyState message="Travel is ready for the next feature slice." /></main>;
  if (error) return <main className="page" id="main-content"><ErrorState message={error} /></main>;
  if (!travel) return <main className="page" id="main-content"><LoadingState message="Loading travel envelopes…" /></main>;

  const countedTwice = travel.trips.reduce((sum, trip) => sum + trip.spent_eur, 0)
    - travel.total_spent_eur > 0.005;

  return (
    <main className="page" id="main-content">
      <div className="page-head">
        <h1>Travel</h1>
        {travel.trips.length === 0 && (
          <>
            <p className="muted">No trips yet, so no spending belongs to a trip.</p>
            <button type="button" onClick={() => nameInput.current?.focus()}>Create a trip</button>
          </>
        )}
      </div>
      {formError && <p role="alert" aria-label={formError}>{formError}</p>}
      {savedMessage && <p role="status" aria-label={savedMessage}>{savedMessage}</p>}
      <TravelOverview client={client} csrfToken={csrfToken} onSaved={refresh} />
      <div className="split">
      <div className="split-side">
      <section className="panel" aria-labelledby="new-trip-heading">
        <h2 id="new-trip-heading">Plan a trip</h2>
        <form className="activity-form" onSubmit={submitCreate}>
          <label htmlFor="travel-name">Trip name</label>
          <input id="travel-name" ref={nameInput} value={name} placeholder="e.g. Lisbon week"
                 onChange={(event) => setName(event.target.value)} />
          <label htmlFor="travel-destination">Destination (optional)</label>
          <input id="travel-destination" value={destination}
                 onChange={(event) => setDestination(event.target.value)} />
          <label htmlFor="travel-start">Start date</label>
          <input id="travel-start" type="date" value={startDate}
                 onChange={(event) => setStartDate(event.target.value)} />
          <label htmlFor="travel-end">End date</label>
          <input id="travel-end" type="date" value={endDate}
                 onChange={(event) => setEndDate(event.target.value)} />
          <label htmlFor="travel-envelope">Envelope (EUR)</label>
          <input id="travel-envelope" type="number" min={0} step={100}
                 value={envelope}
                 onChange={(event) => setEnvelope(event.target.value)} />
          <label htmlFor="travel-currency">Local currency</label>
          <select id="travel-currency" value={currency}
                  onChange={(event) => setCurrency(event.target.value)}>
            {currencies.map((code) => <option key={code}>{code}</option>)}
          </select>
          <label htmlFor="travel-participants">Participants (comma-separated, optional)</label>
          <input id="travel-participants" value={participants}
                 onChange={(event) => setParticipants(event.target.value)} />
          <button type="submit"
                  disabled={!csrfToken || !name.trim() || busy('travel-create')}>Create trip</button>
        </form>
      </section>
      </div>
      <div className="split-main">
      <section className="panel">
        <h2>Trips</h2>
        {travel.trips.length === 0 ? <EmptyState message="No trips yet." /> : (
          <>
          <p><strong>All trips: {fromEur(travel.total_spent_eur)} spent of {fromEur(travel.total_envelope_eur)} in envelopes</strong></p>
          <p className="muted">
            Counts expenses linked to a trip, and travel expenses inside its dates up to {travel.as_of}.
            The travel period above does not change this total.
            {countedTwice && ' An expense inside two trips counts once here.'}
          </p>
          <div className="table-scroll">
            <table aria-label="Travel trips" className="import-table">
              <thead>
                <tr>
                  <th scope="col">Trip</th>
                  <th scope="col">Destination</th>
                  <th scope="col">Dates</th>
                  <th scope="col">Envelope</th>
                  <th scope="col">Spent</th>
                  <th scope="col">Remaining</th>
                  <th scope="col">Status</th>
                  <th scope="col">Pacing</th>
                  <th scope="col">Actions</th>
                </tr>
              </thead>
              <tbody>
                {travel.trips.map((trip) => (
                  <FragmentRow key={trip.id} trip={trip}
                               client={client} csrfToken={csrfToken}
                               detailsOpen={openDetailsId === trip.id}
                               onToggleDetails={() => setOpenDetailsId(
                                 openDetailsId === trip.id ? null : trip.id)}
                               onChanged={refresh}
                               busy={busy}
                               confirmDeleteId={confirmDeleteId}
                               setConfirmDeleteId={setConfirmDeleteId}
                               openChecklistId={openChecklistId}
                               setOpenChecklistId={setOpenChecklistId}
                               checklistItem={checklistItem}
                               setChecklistItem={setChecklistItem}
                               onDelete={() => void deleteTrip(trip)}
                               onAddItem={() => void addChecklistItem(trip)}
                               onToggleItem={(index) => void toggleChecklistItem(trip, index)} />
                ))}
              </tbody>
            </table>
          </div>
          </>
        )}
      </section>
      </div>
      </div>
    </main>
  );
}

function FragmentRow({ trip, client, csrfToken, detailsOpen, onToggleDetails,
                       onChanged, busy, confirmDeleteId, setConfirmDeleteId,
                       openChecklistId, setOpenChecklistId, checklistItem,
                       setChecklistItem, onDelete, onAddItem,
                       onToggleItem }: {
  trip: TravelTrip;
  client: ApiClient;
  csrfToken: string | null;
  detailsOpen: boolean;
  onToggleDetails: () => void;
  onChanged: () => Promise<void>;
  busy: (scope: string) => boolean;
  confirmDeleteId: string | null;
  setConfirmDeleteId: (id: string | null) => void;
  openChecklistId: string | null;
  setOpenChecklistId: (id: string | null) => void;
  checklistItem: string;
  setChecklistItem: (text: string) => void;
  onDelete: () => void;
  onAddItem: () => void;
  onToggleItem: (index: number) => void;
}) {
  const checklistOpen = openChecklistId === trip.id;
  const deleteOpen = confirmDeleteId === trip.id;
  const checklistBusy = busy(`travel-checklist:${trip.id}`);
  const deleteBusy = busy(`travel-delete:${trip.id}`);
  return (
    <>
      <tr>
        <td>{trip.name}{trip.participants.length > 0 && (
          <span className="muted"> · {trip.participants.length} people</span>)}</td>
        <td>{trip.destination}</td>
        <td>{trip.start_date ?? '—'} – {trip.end_date ?? '—'}</td>
        <td>{fromEur(trip.envelope_eur)}</td>
        <td>{fromEur(trip.spent_eur)}</td>
        <td>{fromEur(trip.remaining_eur)}</td>
        <td>{trip.status}</td>
        <td>{paceLabel(trip)}</td>
        <td>
          <button type="button" aria-label={`Details for ${trip.name}`}
                  aria-expanded={detailsOpen} onClick={onToggleDetails}>Details</button>
          <button type="button"
                  aria-label={`Checklist for ${trip.name}`}
                  aria-expanded={checklistOpen}
                  onClick={() => setOpenChecklistId(checklistOpen ? null : trip.id)}>
            Checklist ({trip.checklist_done}/{trip.checklist_total})
          </button>
          {deleteOpen ? (
            <>
              <button type="button" aria-label={`Confirm delete ${trip.name}`}
                      disabled={deleteBusy} onClick={onDelete}>Confirm delete</button>
              <button type="button" aria-label={`Cancel delete ${trip.name}`}
                      onClick={() => setConfirmDeleteId(null)}>Cancel</button>
            </>
          ) : (
            <button type="button" aria-label={`Delete ${trip.name}`}
                    disabled={deleteBusy}
                    onClick={() => setConfirmDeleteId(trip.id)}>Delete</button>
          )}
        </td>
      </tr>
      {detailsOpen && (
        <tr>
          <td colSpan={9}>
            <TripDetails trip={trip} client={client} csrfToken={csrfToken}
                         onChanged={onChanged} />
          </td>
        </tr>
      )}
      {checklistOpen && (
        <tr>
          <td colSpan={9}>
            <div role="group" aria-label={`Packing checklist for ${trip.name}`}>
              <p className="muted">Packing checklist</p>
              {trip.checklist.length === 0 ? <p className="muted">Nothing packed yet.</p> : (
                <ul>
                  {trip.checklist.map((item, index) => (
                    <li key={`${trip.id}-${index}`}>
                      <label>
                        <input type="checkbox" checked={item.done}
                               aria-label={`Mark ${item.text} ${item.done ? 'not packed' : 'packed'}`}
                               disabled={checklistBusy}
                               onChange={() => onToggleItem(index)} />
                        {' '}{item.text}
                      </label>
                    </li>
                  ))}
                </ul>
              )}
              <label htmlFor={`travel-item-${trip.id}`} className="muted">Add item</label>
              <input id={`travel-item-${trip.id}`} value={checklistItem}
                     onChange={(event) => setChecklistItem(event.target.value)} />
              <button type="button" disabled={checklistBusy || !checklistItem.trim()}
                      onClick={onAddItem}>Add item</button>
            </div>
          </td>
        </tr>
      )}
      {deleteOpen && (
        <tr>
          <td colSpan={9}>
            <p role="alert" aria-label={`Confirm delete ${trip.name}`}>
              Delete “{trip.name}”? Linked expenses stay in your ledger but lose
              their trip.
            </p>
          </td>
        </tr>
      )}
    </>
  );
}
