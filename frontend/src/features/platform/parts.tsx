import type { ReactNode } from "react";
import { count } from "./labels";

/** How much of a limit is used, as words and as a bar. */
export function Usage({ used, limit, show = count }: { used: number; limit: number; show?: (n: number) => string }) {
  const share = limit > 0 ? Math.min(100, (used / limit) * 100) : used > 0 ? 100 : 0;
  return (
    <>
      {show(used)} of {show(limit)} in use
      <span aria-hidden className="mt-1 block h-1.5 max-w-60 rounded bg-mist">
        <span className={`block h-full rounded ${share >= 90 ? "bg-red" : "bg-teal"}`} style={{ width: `${share}%` }} />
      </span>
      {share >= 90 && <span className="block text-sm text-red">{share >= 100 ? "Used up" : "Almost used up"}</span>}
    </>
  );
}

export const Row = ({ label, children }: { label: string; children: ReactNode }) => (
  <div className="grid gap-x-6 border-b py-2.5 sm:grid-cols-[11rem_1fr]">
    <dt className="text-muted">{label}</dt>
    <dd className="break-words">{children}</dd>
  </div>
);

/** A set of choices, each with its own words. */
export function Checks<T extends string>({
  legend,
  hint,
  options,
  value,
  onChange,
}: {
  legend: string;
  hint?: string;
  options: Partial<Record<T, string>>;
  value: T[];
  onChange: (value: T[]) => void;
}) {
  return (
    <fieldset>
      <legend className="font-medium">{legend}</legend>
      {hint && <p className="text-sm text-muted">{hint}</p>}
      <div className="mt-2 grid gap-2">
        {(Object.entries(options) as [T, string][]).map(([key, label]) => (
          <label key={key} className="flex items-center gap-3">
            <input
              type="checkbox"
              className="size-5 shrink-0 accent-teal"
              checked={value.includes(key)}
              onChange={(e) => onChange(e.target.checked ? [...value, key] : value.filter((v) => v !== key))}
            />
            {label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
