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

export type TermAccount = {
  id: string;
  /** Mirrors desktop savings_accounts.goal_name. */
  goalName: string;
  amountEur: number;
  /** active | closed — only ACTIVE balances count as locked principal. */
  status: string;
};

export type Loan = {
  id: string;
  name: string;
  principalEur: number;
};

export type Holding = {
  id: string;
  symbol: string;
  /** Cost basis in EUR (desktop: cost_eur) — the invariant's cash proxy. */
  costEur: number;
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

  /** History editing (r13): full replace by id; hard delete is local-only. */
  updateExpense(e: Expense): Promise<void>;
  deleteExpense(id: string): Promise<void>;
  updateIncome(i: Income): Promise<void>;
  deleteIncome(id: string): Promise<void>;
  updateSavings(s: SavingsEntry): Promise<void>;
  deleteSavings(id: string): Promise<void>;

  /** Fixed-term deposits (FIN-01 'term allocations'). */
  listAccounts(): Promise<TermAccount[]>;
  addAccount(a: TermAccount): Promise<void>;
  updateAccount(a: TermAccount): Promise<void>;
  deleteAccount(id: string): Promise<void>;

  /** Merge server-pulled rows (id-replace, else append). */
  upsertSynced(rows: {
    expenses?: Expense[];
    incomes?: Income[];
    savingsEntries?: SavingsEntry[];
    accounts?: TermAccount[];
    loans?: Loan[];
    holdings?: Holding[];
  }): Promise<void>;

  /** Server remapped a record id at create time; rename locally to match. */
  remapSyncedId(table:
    | "expenses" | "income" | "savings" | "savings_accounts"
    | "loans" | "holdings", fromId: string, toId: string): Promise<void>;

  /** Loans + holdings complete the six FIN-01 sources on-device. */
  listLoans(): Promise<Loan[]>;
  addLoan(l: Loan): Promise<void>;
  updateLoan(l: Loan): Promise<void>;
  deleteLoan(id: string): Promise<void>;
  listHoldings(): Promise<Holding[]>;
  addHolding(h: Holding): Promise<void>;
  updateHolding(h: Holding): Promise<void>;
  deleteHolding(id: string): Promise<void>;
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
  private replaceById<T extends { id: string }>(arr: T[], row: T): void {
    const i = arr.findIndex((x) => x.id === row.id);
    if (i >= 0) arr[i] = row;
  }
  updateExpense(e: Expense): Promise<void> {
    this.replaceById(this.expenses, e);
    return Promise.resolve();
  }
  deleteExpense(id: string): Promise<void> {
    this.expenses = this.expenses.filter((x) => x.id !== id);
    return Promise.resolve();
  }
  updateIncome(i: Income): Promise<void> {
    this.replaceById(this.incomes, i);
    return Promise.resolve();
  }
  deleteIncome(id: string): Promise<void> {
    this.incomes = this.incomes.filter((x) => x.id !== id);
    return Promise.resolve();
  }
  updateSavings(s: SavingsEntry): Promise<void> {
    this.replaceById(this.savingsEntries, s);
    return Promise.resolve();
  }
  deleteSavings(id: string): Promise<void> {
    this.savingsEntries = this.savingsEntries.filter((x) => x.id !== id);
    return Promise.resolve();
  }
  private accountsList: TermAccount[] = [];
  async listAccounts(): Promise<TermAccount[]> {
    return [...this.accountsList];
  }
  addAccount(a: TermAccount): Promise<void> {
    this.accountsList.push(a);
    return Promise.resolve();
  }
  updateAccount(a: TermAccount): Promise<void> {
    this.replaceById(this.accountsList, a);
    return Promise.resolve();
  }
  deleteAccount(id: string): Promise<void> {
    this.accountsList = this.accountsList.filter((x) => x.id !== id);
    return Promise.resolve();
  }
  async remapSyncedId(table:
    | "expenses" | "income" | "savings" | "savings_accounts"
    | "loans" | "holdings", fromId: string, toId: string): Promise<void> {
    const lists: Array<{ id: string }[]> = [this.expenses, this.incomes,
      this.savingsEntries, this.accountsList, this.loanList, this.holdingList];
    const byTable = ["expenses", "income", "savings", "savings_accounts",
      "loans", "holdings"] as const;
    const list = lists[byTable.indexOf(table)];
    const row = list.find((x) => x.id === fromId);
    if (!row || list.some((x) => x.id === toId)) return;
    row.id = toId;
  }
  async upsertSynced(rows: {
    expenses?: Expense[];
    incomes?: Income[];
    savingsEntries?: SavingsEntry[];
    accounts?: TermAccount[];
    loans?: Loan[];
    holdings?: Holding[];
  }): Promise<void> {
    const put = <T extends { id: string }>(arr: T[], row: T): void => {
      const i = arr.findIndex((x) => x.id === row.id);
      if (i >= 0) arr[i] = row;
      else arr.push(row);
    };
    for (const e of rows.expenses ?? []) put(this.expenses, e);
    for (const i of rows.incomes ?? []) put(this.incomes, i);
    for (const s of rows.savingsEntries ?? []) put(this.savingsEntries, s);
    for (const a of rows.accounts ?? []) put(this.accountsList, a);
    for (const l of rows.loans ?? []) put(this.loanList, l);
    for (const h of rows.holdings ?? []) put(this.holdingList, h);
  }
  private loanList: Loan[] = [];
  async listLoans(): Promise<Loan[]> {
    return [...this.loanList];
  }
  addLoan(l: Loan): Promise<void> {
    this.loanList.push(l);
    return Promise.resolve();
  }
  updateLoan(l: Loan): Promise<void> {
    this.replaceById(this.loanList, l);
    return Promise.resolve();
  }
  deleteLoan(id: string): Promise<void> {
    this.loanList = this.loanList.filter((x) => x.id !== id);
    return Promise.resolve();
  }
  private holdingList: Holding[] = [];
  async listHoldings(): Promise<Holding[]> {
    return [...this.holdingList];
  }
  addHolding(h: Holding): Promise<void> {
    this.holdingList.push(h);
    return Promise.resolve();
  }
  updateHolding(h: Holding): Promise<void> {
    this.replaceById(this.holdingList, h);
    return Promise.resolve();
  }
  deleteHolding(id: string): Promise<void> {
    this.holdingList = this.holdingList.filter((x) => x.id !== id);
    return Promise.resolve();
  }
}

/** Chosen once the native module lands; screens only ever see LocalStore. */
export function openStore(): LocalStore {
  return new MemoryStore();
}
