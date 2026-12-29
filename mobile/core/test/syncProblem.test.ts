import assert from "node:assert/strict";
import test from "node:test";

import { CannotReachPc } from "../../src/syncClient.ts";
import { afterFailure, AppLocked, NO_PROBLEM } from "../../src/syncProblem.ts";

const away = new CannotReachPc("Cannot reach the PC");
const refused = new Error("sync failed (401) UNAUTHORIZED: no");

test("without the PC, an automatic sync is no error and a sync of the user is one", () => {
  assert.deepEqual(afterFailure(NO_PROBLEM, away, true), { error: null, passing: false, unreachable: true });
  assert.deepEqual(afterFailure(NO_PROBLEM, away, false), { error: "Cannot reach the PC", passing: true, unreachable: false });
});

test("a real problem is an error in an automatic sync too, and stays when the PC is away later", () => {
  const problem = afterFailure({ ...NO_PROBLEM, unreachable: true }, refused, true);
  assert.deepEqual(problem, { error: refused.message, passing: false, unreachable: false });
  const later = afterFailure(problem, away, true);
  assert.deepEqual(later, { error: refused.message, passing: false, unreachable: true });
  assert.equal(afterFailure(later, away, true).error, refused.message);
});

test("an automatic sync without the PC replaces an error about the connection or the lock", () => {
  for (const error of [away, new AppLocked()]) {
    assert.deepEqual(afterFailure(afterFailure(NO_PROBLEM, error, false), away, true), { ...NO_PROBLEM, unreachable: true });
  }
});

test("a lock during an automatic sync shows nothing, because the unlock syncs again", () => {
  assert.deepEqual(afterFailure(NO_PROBLEM, new AppLocked(), true), NO_PROBLEM);
});
