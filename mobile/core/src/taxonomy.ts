/**
 * Category taxonomy - parity twin of domain/taxonomy.py CATEGORIES.
 * Insertion order is significant (category list rendering).
 */
export const CATEGORIES: Record<string, string[]> = {
  "Housing & Utilities": ["Rent / Mortgage", "Electricity", "Gas & Heating", "Water", "Internet & Phone", "Home Insurance", "Building Maintenance", "Furniture & Appliances"],
  "Groceries": ["Groceries"],
  "Dining Out": ["Restaurants & Takeaway", "Coffee & Snacks", "Food Delivery", "Work Lunch"],
  "Transport": ["Fuel", "Public Transit", "Taxi / Uber", "Car Insurance", "Car Maintenance", "Parking", "Tolls"],
  "Travel": ["Flights & Trains", "Hotels & Lodging", "Tours & Activities"],
  "Health": ["Gym & Fitness", "Pharmacy", "Doctor / Specialist", "Dental", "Supplements", "Mental Health"],
  "Entertainment": ["Streaming Services", "Cinema & Theater", "Concerts & Events", "Going Out", "Hobbies", "Books & Courses"],
  "Shopping": ["Clothing & Accessories", "Beauty & Skincare", "Haircut & Grooming", "Gifts"],
  "Subscriptions & Software": ["Subscriptions & Software"],
  "Fees & Taxes": ["Taxes & Fees", "Bank & ATM Fees"],
  "Loans & Debt": ["Loan Repayment", "Interest", "Credit Card", "Other Debt"],
  "Other": ["Charity & Donations", "Miscellaneous"],
};

export const CAT_LIST: string[] = Object.keys(CATEGORIES);
export const ALL_SUBCATS: string[] =
  [...new Set(Object.values(CATEGORIES).flat())].sort();
