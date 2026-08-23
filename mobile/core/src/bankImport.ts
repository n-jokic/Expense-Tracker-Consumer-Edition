/**
 * Bank-import keyword categorizer + format detection - parity twin
 * of bank_import.categorize_expense / detect_bank_format.
 * Pinned by protocol/golden/bankimport.json.
 */

// Insertion order matters: first matching keyword wins (Python dict).
export const KEYWORD_MAP: Record<string, [string, string]> = {
  "lidl": ["Groceries", "Groceries"],
  "kaufland": ["Groceries", "Groceries"],
  "carrefour": ["Groceries", "Groceries"],
  "mega image": ["Groceries", "Groceries"],
  "penny": ["Groceries", "Groceries"],
  "aldi": ["Groceries", "Groceries"],
  "rewe": ["Groceries", "Groceries"],
  "edeka": ["Groceries", "Groceries"],
  "tesco": ["Groceries", "Groceries"],
  "supermarket": ["Groceries", "Groceries"],
  "grocery": ["Groceries", "Groceries"],
  "mcdonald": ["Dining Out", "Restaurants & Takeaway"],
  "kfc": ["Dining Out", "Restaurants & Takeaway"],
  "burger king": ["Dining Out", "Restaurants & Takeaway"],
  "subway": ["Dining Out", "Restaurants & Takeaway"],
  "pizza": ["Dining Out", "Restaurants & Takeaway"],
  "restaurant": ["Dining Out", "Restaurants & Takeaway"],
  "wolt": ["Dining Out", "Food Delivery"],
  "glovo": ["Dining Out", "Food Delivery"],
  "bolt food": ["Dining Out", "Food Delivery"],
  "deliveroo": ["Dining Out", "Food Delivery"],
  "starbucks": ["Dining Out", "Coffee & Snacks"],
  "costa": ["Dining Out", "Coffee & Snacks"],
  "cafe": ["Dining Out", "Coffee & Snacks"],
  "coffee": ["Dining Out", "Coffee & Snacks"],
  "uber": ["Transport", "Taxi / Uber"],
  "bolt": ["Transport", "Taxi / Uber"],
  "cabify": ["Transport", "Taxi / Uber"],
  "petrol": ["Transport", "Fuel"],
  "fuel": ["Transport", "Fuel"],
  "benzina": ["Transport", "Fuel"],
  "rompetrol": ["Transport", "Fuel"],
  "omv": ["Transport", "Fuel"],
  "shell": ["Transport", "Fuel"],
  "bp ": ["Transport", "Fuel"],
  "metrorex": ["Transport", "Public Transit"],
  "stb": ["Transport", "Public Transit"],
  "transit": ["Transport", "Public Transit"],
  "parking": ["Transport", "Parking"],
  "rent": ["Housing & Utilities", "Rent / Mortgage"],
  "chiria": ["Housing & Utilities", "Rent / Mortgage"],
  "mortgage": ["Housing & Utilities", "Rent / Mortgage"],
  "electrica": ["Housing & Utilities", "Electricity"],
  "enel": ["Housing & Utilities", "Electricity"],
  "electricity": ["Housing & Utilities", "Electricity"],
  "gas": ["Housing & Utilities", "Gas & Heating"],
  "water": ["Housing & Utilities", "Water"],
  "internet": ["Housing & Utilities", "Internet & Phone"],
  "digi": ["Housing & Utilities", "Internet & Phone"],
  "orange": ["Housing & Utilities", "Internet & Phone"],
  "vodafone": ["Housing & Utilities", "Internet & Phone"],
  "telekom": ["Housing & Utilities", "Internet & Phone"],
  "gym": ["Health", "Gym & Fitness"],
  "fitness": ["Health", "Gym & Fitness"],
  "world class": ["Health", "Gym & Fitness"],
  "pharmacy": ["Health", "Pharmacy"],
  "farmacia": ["Health", "Pharmacy"],
  "catena": ["Health", "Pharmacy"],
  "sensiblu": ["Health", "Pharmacy"],
  "doctor": ["Health", "Doctor / Specialist"],
  "dentist": ["Health", "Dental"],
  "dental": ["Health", "Dental"],
  "netflix": ["Entertainment", "Streaming Services"],
  "spotify": ["Entertainment", "Streaming Services"],
  "hbo": ["Entertainment", "Streaming Services"],
  "disney": ["Entertainment", "Streaming Services"],
  "amazon prime": ["Entertainment", "Streaming Services"],
  "apple tv": ["Entertainment", "Streaming Services"],
  "cinema": ["Entertainment", "Cinema & Theater"],
  "movie": ["Entertainment", "Cinema & Theater"],
  "theater": ["Entertainment", "Cinema & Theater"],
  "concert": ["Entertainment", "Concerts & Events"],
  "festival": ["Entertainment", "Concerts & Events"],
  "steam": ["Entertainment", "Hobbies"],
  "playstation": ["Entertainment", "Hobbies"],
  "xbox": ["Entertainment", "Hobbies"],
  "zara": ["Shopping", "Clothing & Accessories"],
  "h&m": ["Shopping", "Clothing & Accessories"],
  "mango": ["Shopping", "Clothing & Accessories"],
  "clothing": ["Shopping", "Clothing & Accessories"],
  "haircut": ["Shopping", "Haircut & Grooming"],
  "salon": ["Shopping", "Haircut & Grooming"],
  "adobe": ["Subscriptions & Software", "Subscriptions & Software"],
  "microsoft": ["Subscriptions & Software", "Subscriptions & Software"],
  "google": ["Subscriptions & Software", "Subscriptions & Software"],
  "dropbox": ["Subscriptions & Software", "Subscriptions & Software"],
  "tax": ["Fees & Taxes", "Taxes & Fees"],
  "anaf": ["Fees & Taxes", "Taxes & Fees"],
  "loan payment": ["Loans & Debt", "Loan Repayment"],
  "installment": ["Loans & Debt", "Loan Repayment"],
  "kredit": ["Loans & Debt", "Loan Repayment"],
  "credit card": ["Loans & Debt", "Credit Card"],
  "mastercard": ["Loans & Debt", "Credit Card"],
  "visa": ["Loans & Debt", "Credit Card"],
  "interest": ["Loans & Debt", "Interest"],
};

/** Keyword match: first table hit wins; else Other/Miscellaneous. */
export function categorizeExpense(description: string): [string, string] {
  const descLower = String(description ?? "").toLowerCase();
  for (const kw of Object.keys(KEYWORD_MAP)) {
    if (descLower.includes(kw)) return KEYWORD_MAP[kw];
  }
  return ["Other", "Miscellaneous"];
}

/** Detect bank CSV flavor from column names. */
export function detectBankFormat(columns: string[]): string {
  const cols = (columns ?? []).map((c) => String(c).toLowerCase());
  if (cols.includes("started date")) return "revolut";
  if (cols.includes("amount (eur)") || (cols.includes("payee") && cols.join(" ").includes("amount (eur)"))) return "n26";
  if (cols.includes("source amount") || cols.includes("source currency")) return "wise";
  return "generic";
}
