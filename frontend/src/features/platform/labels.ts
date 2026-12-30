import type { Schemas } from "@/services/api";

export type Module = Schemas["SubscriptionPatch"]["modules_off"] extends (infer M)[] | undefined ? M : never;
export type Area = Schemas["SupportIn"]["areas"][number];

export const MODULES: Record<Module, string> = {
  sales: "Selling",
  finance: "Books",
  assistant: "AI assistant",
  connections: "Tax and payment connections",
};
export const AREAS: Record<Area, string> = {
  people: "People and roles",
  research: "Surveys and opportunities",
  purchasing: "Suppliers, purchasing and imports",
  stock: "Stock",
  sales: "Customers and sales",
  finance: "Books",
};
export const SWITCHES: Record<string, [name: string, off: string]> = {
  ai: ["AI assistant", "Running questions stop at their next step."],
  exports: ["Copies of all records", "Nobody can start a new copy. Finished ones can still be downloaded."],
  fiscal: ["Tax connection", "Documents wait and are sent once it is allowed again."],
  payments: ["Payment messages", "Providers are asked to try again later. No payment is lost."],
};
export const CHECKS: Record<string, [name: string, broken: string]> = {
  worker: ["Background work", "Mails, books and copies are not made"],
  slow_worker: ["Large copies", "Copies of all records are not made"],
  ai_worker: ["Assistant worker", "Questions to the assistant are not answered"],
  backup_full: ["Weekly full backup", "The last full backup is older than 8 days"],
  backup: ["Nightly backup", "The last backup is older than 26 hours"],
  wal_archive: ["Continuous backup", "Changes of the last minutes are not backed up"],
  restore_test: ["Trial restore", "Nobody knows whether the backups can be read"],
};
export const CHARGE = { open: ["Open", "warn"], paid: ["Paid", "good"], cancelled: ["Cancelled", "plain"] } as const;
export const SUPPORT = {
  requested: ["Waiting for a decision", "warn"],
  approved: ["Allowed", "good"],
  refused: ["Refused", "bad"],
  ended: ["Ended", "plain"],
} as const;

export function size(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.ceil(bytes / 1024)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}
export const count = (n: number) => n.toLocaleString("en-GB");

/** "3 minutes", for something that happened then. */
export function since(iso: string, now = Date.now()): string {
  const minutes = Math.max(0, Math.round((now - new Date(iso).getTime()) / 60_000));
  const [n, unit] = minutes < 90 ? [minutes, "minute"] : minutes < 2880 ? [Math.round(minutes / 60), "hour"] : [Math.round(minutes / 1440), "day"];
  return n === 0 ? "less than a minute" : `${n} ${unit}${n === 1 ? "" : "s"}`;
}
