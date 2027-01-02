import { CannotReachPc } from "./syncClient.ts";

/** The app locked during a sync. The unlock starts a new sync. */
export class AppLocked extends Error {
  constructor() { super("Sync paused because the app locked"); }
}

/** What is wrong with the sync. `passing` is true if only the moment was wrong (no
 *  connection, or the app locked). `unreachable`: the last automatic sync found no PC. */
export type SyncProblem = { error: string | null; passing: boolean; unreachable: boolean };
export const NO_PROBLEM: SyncProblem = { error: null, passing: false, unreachable: false };

/** The problem to show after a failed sync. Without the PC, an automatic sync is not an
 *  error, but it does not hide an earlier one that the user must solve. */
export function afterFailure(before: SyncProblem, error: unknown, automatic: boolean): SyncProblem {
  const unreachable = error instanceof CannotReachPc;
  const passing = unreachable || error instanceof AppLocked;
  if (automatic && passing) return { ...(before.passing ? NO_PROBLEM : before), unreachable };
  return { error: error instanceof Error ? error.message : String(error), passing, unreachable: false };
}
