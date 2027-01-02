/**
 * Local ledger contract and dependency-free test store.
 */
import type { RecurringRow, Trip } from "../core/src/merge.ts";

export type Account = { id: string; name: string };

export type Expense = {
  id: string;
  /** What the user typed, in `currency`. null or undefined = the phone does not know it yet. */
  amount?: number | null;
  /** The value from the PC. Until the next sync it is an estimate of the phone. */
  amountEur: number;
  currency: string;
  category: string;
  /** null or undefined = the phone does not know yet what the PC has. "" = empty. */
  subcategory?: string | null;
  description: string;
  /** Like subcategory: null or undefined is not the same as empty. */
  notes?: string | null;
  /** ISO timestamp; day-partitioning uses the UTC date part for now. */
  createdAt: string;
  /** Trip link (sync wire: expenses.trip_id); null = unlinked. Local-only
   *  storage detail — the push layer sends it only when set (pushmap.ts). */
  tripId?: string | null;
  /** The recurring bill of the PC that this expense pays. "" = none, null or undefined =
   *  not known yet. Only for reading: it is never sent. */
  recTemplateId?: string | null;
  /** The PC logged it from a recurring bill. Only for reading, like recTemplateId. */
  recurring?: boolean;
};

export type Income = {
  id: string;
  source: string;
  amountEur: number;
  /** ISO timestamp; day-partitioning uses the UTC date part for now. */
  createdAt: string;
  /** The part of the PC app that wrote it and owns its values. Empty for an entry of the user. */
  managedBy?: string | null;
};

export type SavingsEntry = {
  id: string;
  /** Mirrors desktop goal_name — deposits (+) and withdrawals (-). */
  goalName: string;
  amountEur: number;
  createdAt: string;
  /** A move between the goal and its term deposit: not a new saving. */
  termTransfer?: boolean;
  /** Like Income.managedBy. */
  managedBy?: string | null;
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
  /** What was borrowed (desktop: principal_eur). Payments do not change it. */
  principalEur: number;
  /** active | paid_off. null or undefined = the phone does not know it yet. */
  status?: string | null;
};

export type Holding = {
  id: string;
  symbol: string;
  /** Cost basis in EUR (desktop: cost_eur) — the invariant's cash proxy. */
  costEur: number;
  /** Units on the PC. null or undefined = the phone does not know them yet. Only for reading. */
  quantity?: number | null;
};

/** A recurring bill, made and changed only on the PC. */
export type RecurringBill = RecurringRow;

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
  /** Marks unknown notes, subcategories and bill links as empty. Only right after a complete
   *  snapshot: what it did not contain is not on the PC. */
  settleExpenseDetails(): Promise<void>;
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
    recurring?: RecurringBill[];
    trips?: Trip[];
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

  /** The recurring bills of the PC. Only a sync changes them. */
  listRecurring(): Promise<RecurringBill[]>;
  deleteRecurring(id: string): Promise<void>;
  /** The trips of the PC. Only a sync changes them. */
  listTrips(): Promise<Trip[]>;
  /** Also removes the link of its expenses, as the PC does. */
  deleteTrip(id: string): Promise<void>;
}

/** Process-lifetime test double. Production uses SQLiteStore. */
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
  settleExpenseDetails(): Promise<void> {
    this.expenses = this.expenses.map((e) => ({ ...e, subcategory: e.subcategory ?? "", notes: e.notes ?? "", recTemplateId: e.recTemplateId ?? "" }));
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
    recurring?: RecurringBill[];
    trips?: Trip[];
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
    for (const b of rows.recurring ?? []) put(this.recurringList, b);
    for (const t of rows.trips ?? []) put(this.tripList, t);
  }
  private recurringList: RecurringBill[] = [];
  async listRecurring(): Promise<RecurringBill[]> {
    return [...this.recurringList];
  }
  deleteRecurring(id: string): Promise<void> {
    this.recurringList = this.recurringList.filter((x) => x.id !== id);
    return Promise.resolve();
  }
  private tripList: Trip[] = [];
  async listTrips(): Promise<Trip[]> {
    return [...this.tripList];
  }
  async deleteTrip(id: string): Promise<void> {
    this.expenses = this.expenses.map((e) => e.tripId === id ? { ...e, tripId: null } : e);
    this.tripList = this.tripList.filter((x) => x.id !== id);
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
