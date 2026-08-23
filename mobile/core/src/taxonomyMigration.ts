// Taxonomy migration - parity twin of domain/taxonomy.py remap helpers.
// Pinned by protocol/golden/taxonomymigration.json (54 migration rows).

export type CatSub = [string, string];

export const TAXONOMY_MIGRATION: Array<[string, string, string, string]> = [
  ["Housing", "Rent / Mortgage", "Housing & Utilities", "Rent / Mortgage"],
  ["Housing", "Electricity", "Housing & Utilities", "Electricity"],
  ["Housing", "Gas & Heating", "Housing & Utilities", "Gas & Heating"],
  ["Housing", "Water", "Housing & Utilities", "Water"],
  ["Housing", "Internet & Phone", "Housing & Utilities", "Internet & Phone"],
  ["Housing", "Home Insurance", "Housing & Utilities", "Home Insurance"],
  ["Housing", "Building Maintenance", "Housing & Utilities", "Building Maintenance"],
  ["Housing", "Furniture & Appliances", "Housing & Utilities", "Furniture & Appliances"],
  ["Housing", "", "Housing & Utilities", ""],
  ["Food & Dining", "Groceries", "Groceries", "Groceries"],
  ["Food & Dining", "Restaurants & Takeaway", "Dining Out", "Restaurants & Takeaway"],
  ["Food & Dining", "Coffee & Snacks", "Dining Out", "Coffee & Snacks"],
  ["Food & Dining", "Food Delivery", "Dining Out", "Food Delivery"],
  ["Food & Dining", "Work Lunch", "Dining Out", "Work Lunch"],
  ["Food & Dining", "", "Groceries", "Groceries"],
  ["Transport", "Fuel", "Transport", "Fuel"],
  ["Transport", "Public Transit", "Transport", "Public Transit"],
  ["Transport", "Taxi / Uber", "Transport", "Taxi / Uber"],
  ["Transport", "Car Insurance", "Transport", "Car Insurance"],
  ["Transport", "Car Maintenance", "Transport", "Car Maintenance"],
  ["Transport", "Parking", "Transport", "Parking"],
  ["Transport", "Tolls", "Transport", "Tolls"],
  ["Transport", "Flights & Trains", "Travel", "Flights & Trains"],
  ["Transport", "", "Transport", ""],
  ["Health", "Gym & Fitness", "Health", "Gym & Fitness"],
  ["Health", "Pharmacy", "Health", "Pharmacy"],
  ["Health", "Doctor / Specialist", "Health", "Doctor / Specialist"],
  ["Health", "Dental", "Health", "Dental"],
  ["Health", "Supplements", "Health", "Supplements"],
  ["Health", "Mental Health", "Health", "Mental Health"],
  ["Health", "", "Health", ""],
  ["Entertainment", "Streaming Services", "Entertainment", "Streaming Services"],
  ["Entertainment", "Cinema & Theater", "Entertainment", "Cinema & Theater"],
  ["Entertainment", "Concerts & Events", "Entertainment", "Concerts & Events"],
  ["Entertainment", "Going Out", "Entertainment", "Going Out"],
  ["Entertainment", "Hobbies", "Entertainment", "Hobbies"],
  ["Entertainment", "Books & Courses", "Entertainment", "Books & Courses"],
  ["Entertainment", "Vacation / Travel", "Travel", "Tours & Activities"],
  ["Entertainment", "Hotels & Lodging", "Travel", "Hotels & Lodging"],
  ["Entertainment", "", "Entertainment", ""],
  ["Personal", "Clothing & Accessories", "Shopping", "Clothing & Accessories"],
  ["Personal", "Beauty & Skincare", "Shopping", "Beauty & Skincare"],
  ["Personal", "Haircut & Grooming", "Shopping", "Haircut & Grooming"],
  ["Personal", "Gifts", "Shopping", "Gifts"],
  ["Personal", "", "Shopping", ""],
  ["Loans & Debt", "Loan Repayment", "Loans & Debt", "Loan Repayment"],
  ["Loans & Debt", "Interest", "Loans & Debt", "Interest"],
  ["Loans & Debt", "Credit Card", "Loans & Debt", "Credit Card"],
  ["Loans & Debt", "Other Debt", "Loans & Debt", "Other Debt"],
  ["Other", "Subscriptions & Software", "Subscriptions & Software", "Subscriptions & Software"],
  ["Other", "Taxes & Fees", "Fees & Taxes", "Taxes & Fees"],
  ["Other", "Charity & Donations", "Other", "Charity & Donations"],
  ["Other", "Miscellaneous", "Other", "Miscellaneous"],
  ["Other", "", "Other", "Miscellaneous"],
];

export const CATEGORY_RENAMES: Record<string, string> = {
  Housing: "Housing & Utilities",
  "Food & Dining": "Groceries",
  Personal: "Shopping",
};

const TRAVEL_SUBCATS = new Set(["Vacation / Travel", "Hotels & Lodging", "Flights & Trains"]);

const LOOKUP = new Map<string, CatSub>(
  TAXONOMY_MIGRATION.map(([oc, os_, nc, ns]) => [oc + "|" + os_, [nc, ns] as CatSub]),
);

/** Legacy (category, subcategory) -> current taxonomy (identity when unknown). */
export function remapCategorySubcategory(category?: string | null, subcategory: string = ""): CatSub {
  const cat = category ?? "";
  const sub = subcategory ?? "";
  return LOOKUP.get(cat + "|" + sub) ?? [cat, sub];
}

/** Fun-pool remap with order-preserving de-dup. */
export function remapFunCategories(entries: Array<string | null | undefined>): string[] {
  const out: string[] = [];
  for (const raw of entries ?? []) {
    const e = String(raw ?? "").trim();
    if (e === "Food & Dining") out.push("Dining Out");
    else if (e === "Groceries") continue;
    else if (e) out.push(e);
  }
  return [...new Set(out)];
}

/** Travel-pool remap: Entertainment and travel-ish pairs fold into Travel. */
export function remapTravelCategories(entries: Array<string | null | undefined>): string[] {
  const out: string[] = [];
  for (const raw of entries ?? []) {
    const e = String(raw ?? "").trim();
    if (!e) continue;
    const sep = " › ";
    if (e.includes(sep)) {
      const sub = e.slice(e.indexOf(sep) + sep.length).trim();
      if (TRAVEL_SUBCATS.has(sub)) {
        out.push("Travel");
        continue;
      }
    } else if (e === "Entertainment") {
      out.push("Travel");
      continue;
    }
    out.push(e);
  }
  return [...new Set(out)];
}
