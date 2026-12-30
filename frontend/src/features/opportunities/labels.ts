export const COMPONENTS: Record<string, string> = {
  demand: "Demand",
  margin: "Gross margin",
  willingness: "Willingness to buy",
  frequency: "How often they buy",
  competition: "Competition",
  capital: "Return on capital",
  handling: "Shipping and storage",
};

/** What to do about a part of the score that is unknown. */
export const MISSING: Record<string, string> = {
  demand: "Ask buyers how much they need each month, and at what price.",
  margin: "Enter a supplier offer with all its costs, and the sales tax if surveyed prices include it.",
  willingness: "Ask buyers how ready they are to switch.",
  frequency: "Ask buyers how often they buy.",
  competition: "Rate the competition below.",
  capital: "Needs demand, a price and a complete supplier offer.",
  handling: "Rate shipping and storage below.",
};

export const NOTES: Record<string, string> = {
  prices_left_out: "Some prices are left out, because it is not known whether they include tax, or the tax rate is not set",
  no_open_quote: "No supplier offer is open",
  no_complete_quote: "Supplier offers exist, but part of their cost is unknown",
  specification_unchecked: "Nobody has checked whether the cheapest offer meets the specification",
  no_profit: "The cost is as high as the price or higher",
  exceeds_capital: "The base scenario needs more capital than you have available",
};

export const REASONS: Record<string, string> = {
  few_businesses: "fewer than 5 businesses asked",
  under_15_businesses: "fewer than 15 businesses asked",
  old_visits: "last visit more than 90 days ago",
  wide_prices: "prices differ widely",
};

export const SCENARIOS = { conservative: "Conservative", base: "Base", optimistic: "Optimistic" } as const;

/** Drops needless zeros: "73.0" becomes "73". */
export const plain = (value: string | null | undefined, unit = "") =>
  value === null || value === undefined ? "Not known" : `${value.includes(".") ? value.replace(/\.?0+$/, "") : value}${unit}`;
