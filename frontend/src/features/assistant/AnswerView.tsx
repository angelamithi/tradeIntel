import { Fragment } from "react";
import { Link } from "react-router";
import { useCan } from "@/security/session";
import type { Schemas } from "@/services/api";

type Result = Schemas["Result"];
type Fact = Schemas["Fact"];

const shown = (f: Fact) => (f.unit ? `${f.value}${f.unit === "%" ? "" : " "}${f.unit}` : f.value);

/** The record behind a figure, when this person can open it. */
function useSource() {
  const can = useCan();
  return (f: Fact): string | undefined => {
    if (f.source_type === "survey") return can("survey:read_all") ? `/research/${f.source_id}` : undefined;
    if (f.source_type === "supplier_quote") return "/suppliers?tab=offers";
    if (f.source_type === "shipment") return `/shipments/${f.source_id}`;
    if (f.source_type === "purchase_order") return `/purchasing/${f.source_id}`;
    if (f.source_type === "sales_order") return `/sales/orders/${f.source_id}`;
    if (f.source_type === "customer") return `/customers/${f.source_id}`;
    if (f.source_type === "sales") return "/sales";
    if (f.source_type === "finance") return "/books";
    if (f.source_type === "payable") return "/money?tab=owed";
    if (f.source_type === "stock") return `/stock/${f.source_id}`;
    if (f.source_type === "prices") return "/research?tab=prices";
    return can("opportunity:read_all") ? `/opportunities/${f.source_id}` : undefined;
  };
}

/**
 * An answer as plain text. The model wrote the sentences with references in braces, and the figures come from the
 * records. Everything is rendered as text nodes, so nothing the model writes can become markup or a link.
 */
export function AnswerView({ result }: { result: Result }) {
  const source = useSource();
  const facts = new Map(result.facts.map((f) => [f.ref, f]));
  const figures = result.facts.filter((f) =>f.ref.startsWith("F") && !f.hidden);
  return (
    <div className="grid gap-4">
      {result.points.length > 0 ? (
        <ul className="grid max-w-[70ch] gap-2">
          {result.points.map((p, i) => (
            <li key={i} className="border-l-3 border-teal pl-3">
              {p.text.split(/\{([A-Z]\d+)\}/).map((part, j) => {
                const fact = j % 2 === 1 ? facts.get(part) : undefined;
                return <Fragment key={j}>{fact ? <strong>{shown(fact)}</strong> : part}</Fragment>;
              })}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-muted">No sentence of this answer could be checked against your records, so none is shown.</p>
      )}
      {result.limits && <p className="max-w-[70ch] text-muted">Keep in mind: {result.limits}</p>}
      {result.withheld > 0 && (
        <p className="text-amber">
          {result.withheld === 1 ? "One sentence was" : `${result.withheld} sentences were`} left out, because of a figure or address
          that does not come from your records.
        </p>
      )}
      {figures.length > 0 && (
        <details>
          <summary className="cursor-pointer font-medium text-teal">Where the figures come from</summary>
          <ul className="mt-2 border-t">
            {figures.map((f) => {
              const link = source(f);
              const about = [f.about, f.supplier].map((r) => facts.get(r ?? "")?.value).filter(Boolean).join(", ");
              return (
                <li key={f.ref} className="grid gap-x-4 border-b py-2 sm:grid-cols-[1fr_auto]">
                  <span>
                    {f.label}
                    {about && <span className="block text-sm text-muted">{about}</span>}
                  </span>
                  <span className="tabular-nums">
                    {shown(f)}{" "}
                    {link && (
                      <Link to={link} className="ml-2 text-teal underline underline-offset-3" aria-label={`Open the record for ${f.label}`}>
                        Open
                      </Link>
                    )}
                  </span>
                </li>
              );
            })}
          </ul>
        </details>
      )}
    </div>
  );
}
