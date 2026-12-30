import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { Badge, DataTable, QueryState } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { money } from "@/features/research/labels";
import { useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { Form } from "./forms";
import { useAccounts } from "./labels";

type BankLine = Schemas["BankLineOut"];
type BookLine = Schemas["BookLineOut"];

/** The statement next to the books. What only the bank knows is entered where it belongs, then matched here. */
export function Bank() {
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const places = (useAccounts().data ?? []).filter((a) => a.is_money && a.is_active);
  const [chosen, setChosen] = useState("");
  const account = chosen || places.find((a) => a.role === "bank")?.id || "";
  const [importing, setImporting] = useState(false);
  const [matching, setMatching] = useState<BankLine>();
  const [all, setAll] = useState(false);
  const query = { account_id: account };
  const position = useQuery({
    queryKey: scope("bank-position", account),
    queryFn: () => call(api.GET("/api/v1/bank-position", { params: { query } })),
    enabled: !!account,
  });
  const lines = useQuery({
    queryKey: scope("bank-lines", account, all),
    queryFn: () => call(api.GET("/api/v1/bank-lines", { params: { query: { ...query, open_only: !all } } })),
    enabled: !!account,
  });
  const match = useAction(
    (v: { line: string; ids: string[] }) =>
      call(
        api.POST("/api/v1/bank-lines/{line_id}/match", {
          params: { path: { line_id: v.line } },
          body: { journal_line_ids: v.ids },
        }),
      ),
    "Matched",
    () => setMatching(undefined),
  );
  const undo = useAction(
    (id: string) => call(api.POST("/api/v1/bank-lines/{line_id}/unmatch", { params: { path: { line_id: id } } })),
    "No longer matched",
  );
  const p = position.data;
  return (
    <>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <Field label="Account">
          <Select value={account} onChange={(e) => setChosen(e.target.value)}>
            {places.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </Select>
        </Field>
        <Button onClick={() => setImporting(true)}>Import statement</Button>
      </div>
      <QueryState query={position}>
        {p && (
          <dl className="mb-6 grid max-w-xl grid-cols-[1fr_auto] gap-x-6 gap-y-1.5 border-y py-3 tabular-nums">
            {(
              [
                ["In the books", p.book_balance],
                ["In the books, not on a statement", p.only_in_books],
                ["On a statement, not in the books", p.only_on_statement],
                ["Balance on the statement", p.statement_balance],
              ] as const
            ).map(([name, value]) => (
              <div key={name} className="contents">
                <dt className="text-muted">{name}</dt>
                <dd className="text-right">{value === null ? "Not known" : money(value, base)}</dd>
              </div>
            ))}
            {p.unexplained !== null && (
              <>
                <dt className="font-semibold">Not explained</dt>
                <dd className={Number(p.unexplained) ? "text-right font-semibold text-red" : "text-right font-semibold"}>
                  {money(p.unexplained, base)}
                </dd>
              </>
            )}
          </dl>
        )}
      </QueryState>
      <FormError error={match.error ?? undo.error} />
      <div className="mb-3 flex items-end justify-between gap-4">
        <h2 className="text-lg">Lines of the statement</h2>
        <label className="flex items-center gap-2">
          <input type="checkbox" className="size-5 accent-teal" checked={all} onChange={(e) => setAll(e.target.checked)} />
          Show matched ones too
        </label>
      </div>
      <QueryState query={lines} isEmpty={lines.data?.length === 0} empty="No open lines. Everything on the statement is in the books.">
        <DataTable
          caption="Lines of the statement"
          rows={lines.data ?? []}
          rowKey={(l) => l.id}
          columns={[
            {
              header: "Line",
              cell: (l) => (
                <>
                  <strong className="font-medium">{l.reference || l.description || "No reference"}</strong>
                  <span className="block text-sm text-muted">
                    {formatDate(l.booked_on)}
                    {l.reference && l.description && `, ${l.description}`}
                  </span>
                </>
              ),
            },
            { header: "Amount", className: "tabular-nums", cell: (l) => money(l.amount, base) },
            {
              header: "In the books",
              cell: (l) =>
                l.matched.length ? (
                  l.matched.map((m) => (
                    <span key={m.id} className="block">
                      <Badge tone="good">{m.number}</Badge> {m.description}
                    </span>
                  ))
                ) : l.suggestions[0] ? (
                  <Suggestion of={l.suggestions[0]} />
                ) : (
                  <span className="text-muted">Nothing similar</span>
                ),
            },
            {
              header: "",
              cell: (l) =>
                l.matched.length ? (
                  <Button size="sm" variant="ghost" aria-label={`Undo ${l.reference}`} onClick={() => undo.mutate(l.id)}>
                    Undo
                  </Button>
                ) : (
                  <span className="inline-flex flex-wrap gap-2">
                    {l.suggestions[0] && (
                      <Button
                        size="sm"
                        aria-label={`This one for ${l.reference}`}
                        onClick={() => match.mutate({ line: l.id, ids: [l.suggestions[0]!.id] })}
                      >
                        This one
                      </Button>
                    )}
                    <Button size="sm" variant="secondary" aria-label={`Choose for ${l.reference}`} onClick={() => setMatching(l)}>
                      Choose
                    </Button>
                  </span>
                ),
            },
          ]}
        />
      </QueryState>
      <Dialog open={importing} onOpenChange={setImporting} title="Import statement">
        <StatementForm account={account} onDone={() => setImporting(false)} />
      </Dialog>
      <Dialog
        open={!!matching}
        onOpenChange={() => setMatching(undefined)}
        title={`Match ${matching ? money(matching.amount, base) : ""}`}
        description="One line of a statement can stand for several payments, such as cash paid in together."
      >
        {matching && (
          <Choose
            line={matching}
            from={p?.open_book_lines ?? []}
            pending={match.isPending}
            error={match.error}
            onChoose={(ids) => match.mutate({ line: matching.id, ids })}
          />
        )}
      </Dialog>
    </>
  );
}

const Suggestion = ({ of }: { of: BookLine }) => (
  <>
    Perhaps {of.number}
    <span className="block text-sm text-muted">
      {formatDate(of.posted_on)}, {of.description}
    </span>
  </>
);

function Choose({
  line,
  from,
  onChoose,
  pending,
  error,
}: {
  line: BankLine;
  from: BookLine[];
  onChoose: (ids: string[]) => void;
  pending: boolean;
  error: unknown;
}) {
  const { base_currency: base } = useTenant();
  const [ids, setIds] = useState<string[]>([]);
  const sum = from.filter((x) => ids.includes(x.id)).reduce((s, x) => s + Math.round(Number(x.amount) * 100), 0);
  const left = Math.round(Number(line.amount) * 100) - sum;
  if (from.length === 0)
    return <p className="text-muted">Everything in the books is matched. Enter this line first, for example as an expense.</p>;
  return (
    <div className="grid gap-4">
      <ul className="grid max-h-80 gap-1 overflow-y-auto border-y py-2">
        {from.map((x) => (
          <li key={x.id}>
            <label className="flex min-h-11 items-center gap-3">
              <input
                type="checkbox"
                className="size-5 shrink-0 accent-teal"
                checked={ids.includes(x.id)}
                onChange={(e) => setIds(e.target.checked ? [...ids, x.id] : ids.filter((i) => i !== x.id))}
              />
              <span className="grow">
                {x.number}, {x.description}
                <span className="block text-sm text-muted">{formatDate(x.posted_on)}</span>
              </span>
              <span className="tabular-nums">{money(x.amount, base)}</span>
            </label>
          </li>
        ))}
      </ul>
      <p role="status" className={left ? "text-red" : "text-muted"}>
        {left ? `${money((left / 100).toFixed(2), base)} still missing` : "The amounts are equal"}
      </p>
      <FormError error={error} />
      <Button className="justify-self-start" disabled={!!left || ids.length === 0} pending={pending} onClick={() => onChoose(ids)}>
        Match
      </Button>
    </div>
  );
}

const DELIMITERS = [",", ";", "\t"] as const;

/** Enough to show the columns. The server reads the file properly. */
export function preview(text: string): { delimiter: (typeof DELIMITERS)[number]; rows: string[][] } {
  const first = text.split(/\r?\n/).slice(0, 12);
  const delimiter = [...DELIMITERS].sort((a, b) => first.join().split(b).length - first.join().split(a).length)[0] ?? ",";
  const cells = (row: string) => {
    const out: string[] = [];
    let current = "";
    let quoted = false;
    for (const c of row) {
      if (c === '"') quoted = !quoted;
      else if (c === delimiter && !quoted) {
        out.push(current);
        current = "";
      } else current += c;
    }
    return [...out, current];
  };
  return { delimiter, rows: first.map(cells) };
}

const guess = (header: string[], ...words: string[]) => {
  const i = header.findIndex((h) => words.some((w) => h.toLowerCase().includes(w)));
  return i < 0 ? "" : String(i);
};

function StatementForm({ account, onDone }: { account: string; onDone: () => void }) {
  const [text, setText] = useState("");
  const [skip, setSkip] = useState("1");
  const [format, setFormat] = useState<"dmy" | "ymd" | "mdy">("dmy");
  const [c, setC] = useState({ date: "", amount: "", in: "", out: "", reference: "", description: "", balance: "" });
  const { delimiter, rows } = preview(text);
  const header = rows[Math.max(Number(skip) - 1, 0)] ?? [];
  const col = (v: string) => (v === "" ? null : Number(v));
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/bank-statements", {
          body: {
            account_id: account, content: text, delimiter, skip_rows: Number(skip), date_format: format,
            date_column: Number(c.date), amount_column: col(c.amount), in_column: c.amount ? null : col(c.in),
            out_column: c.amount ? null : col(c.out), reference_column: col(c.reference),
            description_column: col(c.description), balance_column: col(c.balance),
          },
        }),
      ),
    "",
    (r) => {
      toast.success(`${r.added} new lines, ${r.matched} matched by reference${r.known ? `, ${r.known} known already` : ""}`);
      onDone();
    },
  );
  async function read(file?: File) {
    if (!file) return;
    if (file.size > 700_000) return toast.error("Choose a file below 700 KB, for example one month");
    const content = await file.text();
    setText(content);
    const h = preview(content).rows[0] ?? [];
    setC({
      date: guess(h, "date", "completion"),
      amount: guess(h, "amount"),
      in: guess(h, "paid in", "credit", "money in"),
      out: guess(h, "withdrawn", "debit", "money out"),
      reference: guess(h, "receipt", "reference", "ref"),
      description: guess(h, "detail", "description", "narrat"),
      balance: guess(h, "balance"),
    });
    if (/^\d{4}/.test(preview(content).rows[1]?.[Number(guess(h, "date", "completion") || 0)] ?? "")) setFormat("ymd");
  }
  const column = (name: keyof typeof c, label: string, required = false) => (
    <Field label={label}>
      <Select required={required} value={c[name]} onChange={(e) => setC({ ...c, [name]: e.target.value })}>
        <option value="">None</option>
        {header.map((h, i) => (
          <option key={i} value={i}>
            {h.trim().slice(0, 40) || `Column ${i + 1}`}
          </option>
        ))}
      </Select>
    </Field>
  );
  return (
    <Form action={save} submit="Import">
      <Field label="File" hint="A CSV file from your bank or the M-Pesa portal. The books are not changed.">
        <Input type="file" required accept=".csv,.txt,text/csv" className="py-2" onChange={(e) => read(e.target.files?.[0])} />
      </Field>
      {text && (
        <>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Lines before the first payment" hint="Usually 1, the names of the columns">
              <Input required type="number" min={0} max={50} value={skip} onChange={(e) => setSkip(e.target.value)} />
            </Field>
            <Field label="Dates look like">
              <Select value={format} onChange={(e) => setFormat(e.target.value as typeof format)}>
                <option value="dmy">31/12/2026</option>
                <option value="ymd">2026-12-31</option>
                <option value="mdy">12/31/2026</option>
              </Select>
            </Field>
            {column("date", "Column with the date", true)}
            {column("amount", "Amount with a sign")}
            {!c.amount && column("in", "Money in", true)}
            {!c.amount && column("out", "Money out", true)}
            {column("reference", "Reference")}
            {column("description", "Description")}
            {column("balance", "Balance")}
          </div>
          <p className="overflow-x-auto rounded-md bg-mist p-3 text-sm whitespace-nowrap">
            {(rows[Number(skip)] ?? []).join(" | ") || "There is no line after these"}
          </p>
        </>
      )}
    </Form>
  );
}
