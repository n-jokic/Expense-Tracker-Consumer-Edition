import { useState, type FormEvent } from 'react';
import type { ApiClient, TravelPlace, TravelTrip, TravelWeatherDay } from '../api/client';
import { LineChart } from '../components/charts';
import { usePlanActions } from './planActions';

export function paceLabel(trip: TravelTrip): string {
  if (trip.days === 0) return 'No dates';
  if (trip.status === 'PAST') return 'Complete';
  if (trip.envelope_eur <= 0) return 'No envelope';
  if (trip.status === 'UPCOMING') return `Not started · ${trip.days} days · €${trip.per_day_eur.toFixed(2)}/day`;
  const day = `Day ${trip.elapsed_days}/${trip.days}`;
  return trip.pace === 'fast'
    ? `Faster than plan · ${day} · €${trip.planned_to_date_eur.toFixed(2)} planned so far`
    : `On pace · ${day} · €${trip.per_day_eur.toFixed(2)}/day`;
}

export function TripDetails({ trip, client, csrfToken, onChanged }: {
  trip: TravelTrip;
  client: ApiClient;
  csrfToken: string | null;
  onChanged: () => Promise<void>;
}) {
  const [query, setQuery] = useState(trip.destination);
  const [places, setPlaces] = useState<TravelPlace[] | null>(null);
  const [weather, setWeather] = useState<TravelWeatherDay[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const { busy, error, run } = usePlanActions('travel-place', onChanged);

  async function load(request: () => Promise<void>) {
    setLoading(true);
    setLoadError(null);
    try {
      await request();
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : 'The request failed.');
    } finally {
      setLoading(false);
    }
  }

  function search(event: FormEvent) {
    event.preventDefault();
    if (query.trim()) void load(async () => setPlaces(await client.travelPlaces(query.trim())));
  }

  async function choose(place: TravelPlace) {
    if (!csrfToken) return;
    const result = await run('place', (key) => client.updateTrip(trip.id, {
      destination: place.name, latitude: place.latitude, longitude: place.longitude,
    }, trip.revision, csrfToken, key));
    if (result !== 'saved') return;
    setPlaces(null);
    setWeather(null);
    setQuery(place.name);
  }

  const measured = weather?.filter((day) => day.t_max !== null && day.t_min !== null) ?? [];
  const highs = measured.map((day) => day.t_max as number);
  const lows = measured.map((day) => day.t_min as number);

  return (
    <div className="travel-chart" role="group" aria-label={`Details of ${trip.name}`}>
      <p className="muted">
        Local currency {trip.dest_currency}
        {trip.participants.length > 0 && ` · With ${trip.participants.join(', ')}`}
      </p>
      {trip.savings_gap_eur > 0 && (
        <p>Savings gap €{trip.savings_gap_eur.toFixed(2)}. Set aside about €{trip.savings_per_month_eur.toFixed(2)} per month to be ready.</p>
      )}
      {trip.pace_series.length > 0 && (
        <LineChart
          ariaLabel={`Spending of ${trip.name} against the plan: €${trip.pace_series[trip.pace_series.length - 1].spent_eur.toFixed(2)} spent, €${trip.pace_series[trip.pace_series.length - 1].planned_eur.toFixed(2)} planned`}
          xLabels={trip.pace_series.map((point) => point.date.slice(5))}
          series={[
            { label: 'Spent (EUR)', points: trip.pace_series.map((point) => point.spent_eur) },
            { label: 'Even plan (EUR)', points: trip.pace_series.map((point) => point.planned_eur), dashed: true },
          ]} />
      )}
      <h3>Destination and weather</h3>
      <form className="inline-form" onSubmit={search}>
        <input aria-label={`Search a destination for ${trip.name}`} value={query} maxLength={200}
               onChange={(event) => setQuery(event.target.value)} />
        <button type="submit" disabled={loading || !query.trim()}>Look up</button>
      </form>
      <p className="muted">Look up sends the text to OpenStreetMap. The forecast sends the coordinates and the trip dates to open-meteo.com.</p>
      {(loadError || error) && <p role="alert">{loadError || error}</p>}
      {places?.length === 0 && <p role="status">No match found, or you are offline.</p>}
      {places && places.length > 0 && (
        <ul>
          {places.map((place) => (
            <li key={`${place.latitude},${place.longitude}`}>
              {place.name}{' '}
              <button type="button" disabled={!csrfToken || busy} aria-label={`Use ${place.name}`}
                      onClick={() => void choose(place)}>Use this location</button>
            </li>
          ))}
        </ul>
      )}
      {trip.latitude !== null && trip.days > 0 && (
        <button type="button" disabled={loading}
                onClick={() => void load(async () => setWeather(await client.tripWeather(trip.id)))}>
          Show the forecast for {trip.destination}
        </button>
      )}
      {weather && measured.length === 0 && (
        <p role="status">No forecast: the dates are too far away, or you are offline.</p>
      )}
      {weather && measured.length > 0 && (
        <>
          <LineChart ariaLabel={`Forecast for ${trip.destination}`}
                     xLabels={measured.map((day) => day.date.slice(5))}
                     series={[{ label: 'Max °C', points: highs }, { label: 'Min °C', points: lows }]} />
          <p>
            Highest {Math.max(...highs)} °C, lowest {Math.min(...lows)} °C. Rain of 1 mm or more
            on {weather.filter((day) => (day.precip_mm ?? 0) >= 1).length} of {weather.length} days.
            Source: open-meteo.com
          </p>
        </>
      )}
    </div>
  );
}
