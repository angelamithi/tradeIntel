import type { ReactNode } from "react";
import { DataTable } from "@/components/ui/page";
import { plain } from "@/features/opportunities/labels";
import { amount, money } from "@/features/research/labels";
import type { Schemas } from "@/services/api";

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-10">
      <h2 className="mb-3 text-lg">{title}</h2>
      {children}
    </section>
  );
}

export function Totals({ of }: { of: { currency: string; net: string; tax: string; total: string } }) {
  return (
    <dl className="mt-4 ml-auto grid max-w-xs grid-cols-2 gap-y-1 text-right tabular-nums">
      <dt className="text-muted">Before tax</dt>
      <dd>{money(of.net, of.currency)}</dd>
      <dt className="text-muted">Tax</dt>
      <dd>{money(of.tax, of.currency)}</dd>
      <dt className="font-semibold">Total</dt>
      <dd className="font-semibold">{money(of.total, of.currency)}</dd>
    </dl>
  );
}

type Line = Schemas["LineOut"];

export function LineTable<T extends Line>({
  rows,
  currency,
  more,
}: {
  rows: T[];
  currency: string;
  more?: { header: string; cell: (row: T) => ReactNode };
}) {
  return (
    <DataTable
      caption="Products"
      rows={rows}
      rowKey={(i) => i.id}
      columns={[
        {
          header: "Product",
          cell: (i) => (
            <>
              <strong className="font-medium">{i.product}</strong>
              <span className="block text-sm text-muted">{i.sku}</span>
            </>
          ),
        },
        {
          header: "Quantity",
          className: "tabular-nums",
          cell: (i) => (
            <>
              {amount(i.quantity, i.unit_code)}
              {Number(i.units_per_pack) !== 1 && (
                <span className="block text-sm text-muted">
                  {plain(i.units_per_pack)} {i.base_unit_code} each
                </span>
              )}
            </>
          ),
        },
        {
          header: "Price",
          className: "tabular-nums",
          cell: (i) => (
            <>
              {money(i.unit_price, currency)}
              {Number(i.discount_percent) > 0 && (
                <span className="block text-sm text-muted">less {plain(i.discount_percent)}%</span>
              )}
              {i.list_price !== null && i.list_price !== i.unit_price && (
                <span className="block text-sm text-muted">List: {money(i.list_price, currency)}</span>
              )}
            </>
          ),
        },
        {
          header: "Tax",
          cell: (i) => (i.tax_code ? `${i.tax_code} ${plain(i.tax_percent)}%` : "None"),
        },
        { header: "With tax", className: "tabular-nums", cell: (i) => money(i.total, currency) },
        ...(more ? [more] : []),
      ]}
    />
  );
}
