import { formatAmount, type DisplayMoney } from "../core/src/displayMoney.ts";
import { dayLabel } from "../core/src/periods.ts";
import type { TripSummary } from "../core/src/travel.ts";

type Money = Pick<DisplayMoney, "money">;

/** Without an envelope there is nothing to be left, so the row shows the spending. */
export const tripValue = ({ trip, spentEur, leftEur }: TripSummary, { money }: Money): string =>
  trip.envelopeEur <= 0 ? `${money(spentEur)} spent`
    : leftEur < 0 ? `${money(-leftEur)} over` : `${money(leftEur)} left`;

export function tripState({ trip, state, days, elapsed }: TripSummary): string {
  const text = state === "past" ? "Past" : state === "upcoming" ? "Upcoming"
    : days > 0 ? `Active, day ${elapsed} of ${days}` : "Active";
  return trip.archivedAt ? `Archived · ${text}` : text;
}

const datesText = ({ startDate, endDate }: TripSummary["trip"]): string =>
  startDate && endDate ? `${dayLabel(startDate)} to ${dayLabel(endDate)}`
    : startDate ? `From ${dayLabel(startDate)}, without a last day`
      : endDate ? `Until ${dayLabel(endDate)}, without a first day` : "Not set";

/** One trip in words. The texts about the pace say the same as the PC (TripDetails.tsx). */
export function tripFacts(summary: TripSummary, { money }: Money): Array<[label: string, value: string]> {
  const { trip, state, spentEur, leftEur, count, days, elapsed, perDayEur, pace } = summary;
  const { envelopeAmount, envelopeCurrency, envelopeEur } = trip;
  const facts: Array<[string, string]> = [["Status", tripState(summary)], ["Dates", datesText(trip)]];
  if (trip.destination) facts.push(["Destination", trip.destination]);
  if (envelopeEur > 0) {
    // As on the PC, from the EUR value, so that it is always the sum of spent and left.
    const shown = money(envelopeEur);
    const typed = envelopeAmount !== null && envelopeCurrency !== null ? formatAmount(envelopeAmount, envelopeCurrency) : formatAmount(envelopeEur, "EUR");
    facts.push(["Envelope", typed === shown ? shown : `${shown} (set as ${typed})`]);
  } else facts.push(["Envelope", "Not set"]);
  facts.push(["Spent", `${money(spentEur)} in ${count} ${count === 1 ? "expense" : "expenses"}`]);
  if (envelopeEur > 0) {
    facts.push([leftEur < 0 ? "Over the envelope" : "Left", money(Math.abs(leftEur))]);
    if (days > 0 && state === "upcoming") facts.push(["Plan", `${money(perDayEur)} a day for ${days} ${days === 1 ? "day" : "days"}`]);
    if (days > 0 && state === "active") {
      facts.push(["Pace", `${pace === "fast" ? "Faster than plan" : "On pace"}. The plan until today is ${money(perDayEur * elapsed)}, ${money(perDayEur)} a day.`]);
    }
  }
  if (trip.participants.length > 0) facts.push(["Participants", trip.participants.join(", ")]);
  return facts;
}
