/**
 * Walking-skeleton persistence layer (Phase 0).
 *
 * The account and ledger live in a LOCAL encrypted store; nothing leaves the
 * device. SQLCipher-backed implementation arrives with the native dependency
 * install (op-sqlite); until then MemoryStore keeps the app runnable and the
 * interface frozen so screens do not churn.
 */

export type Account = { id: string; name: string };

export type Expense = {
  id: string;
  amountEur: number;
  currency: string;
  category: string;
  note: string;
  /** ISO timestamp; day-partitioning uses the UTC date part for now. */
  createdAt: string;
};

export type Income = {
  id: string;
  source: string;
  amountEur: number;
  /** ISO timestamp; day-partitioning uses the UTC date part for now. */
  createdAt: string;
};

export type SavingsEntry = {
  id: string;
  /** Mirrors desktop goal_name — deposits (+) and withdrawals (-). */
  goalName: string;
  amountEur: number;
  createdAt: string;
};

export interface LocalStore {
  getAccount(): Promise<Account | null>;
  putAccount(account: Account): Promise<void>;
  listExpenses(): Promise<Expense[]>;
  addExpense(e: Expense): Promise<void>;
  listIncomes(): Promise<Income[]>;
  addIncome(i: Income): Promise<void>;
  listSavings(): Promise<SavingsEntry[]>;
  addSavings(s: SavingsEntry): Promise<void>;
}

/** Phase-0 store: process-lifetime only. Replaced by op-sqlite + SQLCipher. */
export class MemoryStore implements LocalStore {
  private account: Account | null = null;
  private expenses: Expense[] = [];
  private incomes: Income[] = [];

  async getAccount(): Promise<Account | null> {
    return this.account;
  }
  async putAccount(a: Account): Promise<void> {
    this.account = a;
  }
  async listExpenses(): Promise<Expense[]> {
    return [...this.expenses];
  }
  async addExpense(e: Expense): Promise<void> {
    this.expenses.push(e);
  }
  async listIncomes(): Promise<Income[]> {
    return [...this.incomes];
  }
  async addIncome(i: Income): Promise<void> {
    this.incomes.push(i);
  }
  private savingsEntries: SavingsEntry[] = [];
  async listSavings(): Promise<SavingsEntry[]> {
    return [...this.savingsEntries];
  }
  async addSavings(s: SavingsEntry): Promise<void> {
    this.savingsEntries.push(s);
  }
}

/** Chosen once the native module lands; screens only ever see LocalStore. */
export function openStore(): LocalStore {
  return new MemoryStore();
}
