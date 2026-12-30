export const BUSINESS_TYPES: Record<string, string> = {
  retailer: "Retailer",
  wholesaler: "Wholesaler",
  supermarket: "Supermarket",
  hardware_store: "Hardware store",
  workshop: "Workshop",
  contractor: "Contractor",
  institution: "Institution",
  distributor: "Distributor",
  other: "Other",
};
export const FREQUENCIES: Record<string, string> = {
  daily: "Daily",
  weekly: "Weekly",
  fortnightly: "Every two weeks",
  monthly: "Monthly",
  quarterly: "Every three months",
  rarely: "Rarely",
};
export const TERMS: Record<string, string> = {
  cash: "Cash",
  on_delivery: "On delivery",
  days_7: "7 days",
  days_14: "14 days",
  days_30: "30 days",
  days_60: "60 days",
  other: "Other",
};
export const TAX: Record<string, string> = { included: "Tax included", excluded: "Before tax", unknown: "Tax not known" };
export const LEVELS: Record<string, string> = { retail: "Retail", wholesale: "Wholesale" };
export const COMMITMENTS: Record<string, string> = {
  none: "None",
  verbal: "Said they would buy",
  written: "Wrote or signed something",
  deposit: "Paid a deposit",
};
/** Hints from the server. They help the reviewer and decide nothing. */
export const FLAGS: Record<string, string> = {
  similar_customer: "A similar business already exists",
  repeat_observation: "Same product and business within a week",
  unusual_price: "Price far from the approved ones",
  selling_below_buying: "Sells below the buying price",
  pack_size_differs: "Pack size differs from the catalogue",
  no_exchange_rate: "No exchange rate, so not comparable",
};
const WILLING = ["", "Would not switch", "Unlikely to switch", "Might switch", "Likely to switch", "Ready to switch"];
export const willingness = (n: number) => WILLING[n] ?? String(n);

/** Formats a decimal text without turning it into a floating-point number first. */
export function money(value: string | null | undefined, currency: string): string {
  if (value === null || value === undefined) return "Not recorded";
  const [whole = "0", fraction = ""] = value.split(".");
  const digits = fraction.replace(/0+$/, "");
  const shown = digits ? `.${digits.padEnd(2, "0").slice(0, 4)}` : "";
  return `${currency} ${whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",")}${shown}`;
}
export const quantity = (value: string) => money(value, "").trim();

/** For estimates per unit: cents are enough from 1 upwards, small values keep four decimals. */
export function estimate(value: string | null | undefined, currency: string): string {
  if (value === null || value === undefined) return "Not known";
  return money(Number(value).toFixed(Math.abs(Number(value)) < 1 ? 4 : 2), currency);
}

const SYMBOLS = new Set(["kg", "g", "mg", "t", "m", "cm", "mm", "km", "l", "ml", "m2", "m3"]);

/** An amount with its unit, as in "1 piece" and "120 pieces". Symbols such as kg have no plural. */
export function amount(value: string | number, unit: string): string {
  const shown = quantity(String(value)).replace(/(\.\d*?)0+$/, "$1");
  if (shown === "1" || SYMBOLS.has(unit)) return `${shown} ${unit}`;
  return `${shown} ${unit}${/(s|x|ch|sh)$/.test(unit) ? "es" : "s"}`;
}
