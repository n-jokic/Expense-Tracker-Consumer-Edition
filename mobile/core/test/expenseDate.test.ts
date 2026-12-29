/** The day of a new expense, income or savings move is the local day, and the same on the phone and in the queue. */
import test from "node:test";
import assert from "node:assert/strict";

import { rowToExpense, rowToIncome, rowToSavingsEntry } from "../src/merge.ts";
import { dayLabel, monthBounds, monthDays, monthLabel, parseDate, shiftMonth } from "../src/periods.ts";
import { changedFields, expenseToFields, incomeToFields, savingsEntryToFields } from "../src/pushmap.ts";

const zone = process.env.TZ;
test.afterEach(() => { if (zone === undefined) delete process.env.TZ; else process.env.TZ = zone; });

// [time zone, moment in UTC, local day]
const moments: Array<[string, string, string]> = [
  ["Europe/Belgrade", "2026-12-29T22:59:59Z", "2026-12-29"], // 23:59:59
  ["Europe/Belgrade", "2026-12-29T23:00:00Z", "2026-12-30"], // midnight
  ["Europe/Belgrade", "2026-12-31T23:30:00Z", "2027-01-01"],
  ["America/Los_Angeles", "2027-01-01T07:59:00Z", "2026-12-31"],
  ["America/Los_Angeles", "2026-03-01T07:30:00Z", "2026-02-28"],
  ["Pacific/Kiritimati", "2028-02-28T10:00:00Z", "2028-02-29"], // UTC+14, leap year
  ["Europe/Belgrade", "2026-03-28T23:30:00Z", "2026-03-29"], // the clock goes forward on this day
  ["Europe/Belgrade", "2026-10-25T22:59:00Z", "2026-10-25"], // the clock goes back on this day
];
for (const [tz, utc, day] of moments) {
  test(`today is ${day} in ${tz} at ${utc}`, (t) => {
    process.env.TZ = tz;
    t.mock.timers.enable({ apis: ["Date"], now: new Date(utc) });
    assert.equal(parseDate("today"), day);
    assert.equal(monthBounds("current").start, day.slice(0, 7) + "-01");
  });
}

test("a saved day does not change in the queue, on the PC or in a label edit, in any time zone", () => {
  for (const tz of ["America/Los_Angeles", "UTC", "Pacific/Kiritimati"]) {
    process.env.TZ = tz;
    for (const createdAt of ["2026-02-28", "2028-02-29", "2026-03-29", "2026-10-25", "2026-12-31", "2027-01-01"]) {
      const fields = expenseToFields({ amountEur: 5, category: "Food", description: "a", createdAt });
      assert.equal(fields.date, createdAt);
      const back = rowToExpense({ id: "e1", ...fields, description: "a" });
      assert.equal(back.createdAt, createdAt);
      assert.deepEqual(changedFields("expenses", expenseToFields(back), expenseToFields({ ...back, description: "b" })), { description: "b" });
      assert.equal(rowToIncome({ id: "i1", ...incomeToFields({ source: "Work", amountEur: 5, createdAt }) }).createdAt, createdAt);
      assert.equal(rowToSavingsEntry({ id: "s1", ...savingsEntryToFields({ goalName: "Trip", amountEur: -5, createdAt }) }).createdAt, createdAt);
    }
  }
});

test("the calendar has the right days, weekdays and names in any time zone", () => {
  for (const tz of ["America/Los_Angeles", "Pacific/Kiritimati"]) {
    process.env.TZ = tz;
    const november = monthDays("2026-11"); // starts on a Sunday
    assert.deepEqual(november.slice(0, 7), [null, null, null, null, null, null, "2026-11-01"]);
    assert.equal(november.at(-1), "2026-11-30");
    assert.equal(monthDays("2026-06")[0], "2026-06-01"); // starts on a Monday
    assert.equal(monthDays("2026-02").at(-1), "2026-02-28");
    assert.equal(monthDays("2028-02").at(-1), "2028-02-29");
    assert.equal(dayLabel("2026-11-01"), "Sun, 1 November 2026");
  }
  assert.equal(monthLabel("2026-11"), "November 2026");
  assert.equal(shiftMonth("2026-01", -1), "2025-12");
  assert.equal(shiftMonth("2026-12", 1), "2027-01");
});
