import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { Documents } from "@/components/Documents";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input } from "@/components/ui/form";
import { Badge, PageHeader, QueryState } from "@/components/ui/page";
import { useCan, useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { Samples } from "../quality/Samples";
import { country } from "./SuppliersPage";

type Contact = Schemas["SupplierContactIn"];

export default function SupplierPage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const can = useCan();
  const query = useQuery({
    queryKey: scope("suppliers", "one", id),
    queryFn: () =>
      call(
        api.GET("/api/v1/suppliers/{supplier_id}", {
          params: { path: { supplier_id: id } },
        }),
      ),
  });
  const s = query.data;
  return (
    <>
      <Link to="/suppliers" className="mb-3 inline-block text-teal underline underline-offset-3">
        All suppliers
      </Link>
      <QueryState query={query}>
        {s && (
          <>
            <PageHeader
              title={s.name}
              description={[country(s.country_code), s.notes].filter(Boolean).join(". ")}
              action={!s.is_active && <Badge>Archived</Badge>}
            />
            <div className="grid gap-10">
              {can("supplier:manage") && <Contacts id={id} />}
              <section>
                <h2 className="mb-3 text-lg">Samples</h2>
                <Samples supplierId={id} />
              </section>
              <section>
                <h2 className="mb-3 text-lg">Files</h2>
                <Documents owner="supplier" id={id} editable={can("supplier:manage")} />
              </section>
            </div>
          </>
        )}
      </QueryState>
    </>
  );
}

function Contacts({ id }: { id: string }) {
  const scope = useScope();
  const [editing, setEditing] = useState(false);
  const query = useQuery({
    queryKey: scope("supplier-contacts", id),
    queryFn: () =>
      call(
        api.GET("/api/v1/suppliers/{supplier_id}/contacts", {
          params: { path: { supplier_id: id } },
        }),
      ),
  });
  const rows = query.data ?? [];
  return (
    <section>
      <h2 className="mb-3 text-lg">People</h2>
      <QueryState
        query={query}
        isEmpty={rows.length === 0}
        empty="Nobody recorded. People are deleted automatically when there was no business for a while."
      >
        <ul className="max-w-3xl border-t">
          {rows.map((c) => (
            <li key={c.id} className="flex flex-wrap justify-between gap-x-6 border-b py-2.5">
              <span>
                <strong className="font-medium">{c.name ?? c.job_role}</strong>
                {c.name && c.job_role && <span className="text-muted">, {c.job_role}</span>}
              </span>
              <span className="break-all">{[c.email, c.phone].filter(Boolean).join(", ")}</span>
            </li>
          ))}
        </ul>
      </QueryState>
      <Button variant="secondary" className="mt-3" onClick={() => setEditing(true)}>
        Edit people
      </Button>
      <Dialog
        open={editing}
        onOpenChange={setEditing}
        title="People at this supplier"
        description="At most three, and only what you need to reach them. Clear a row to delete the person."
      >
        <ContactsForm id={id} contacts={rows} onDone={() => setEditing(false)} />
      </Dialog>
    </section>
  );
}

const blank = { name: "", job_role: "", email: "", phone: "" };

function ContactsForm({
  id,
  contacts,
  onDone,
}: {
  id: string;
  contacts: Schemas["SupplierContactOut"][];
  onDone: () => void;
}) {
  const [rows, setRows] = useState(() =>
    [0, 1, 2].map((i) => {
      const c = contacts[i];
      return c
        ? {
            name: c.name ?? "",
            job_role: c.job_role ?? "",
            email: c.email ?? "",
            phone: c.phone ?? "",
          }
        : blank;
    }),
  );
  const save = useAction(
    () =>
      call(
        api.PUT("/api/v1/suppliers/{supplier_id}/contacts", {
          params: { path: { supplier_id: id } },
          body: {
            contacts: rows
              .filter((r) => Object.values(r).some((v) => v.trim()))
              .map((r): Contact => ({
                name: r.name || null,
                job_role: r.job_role || null,
                email: r.email || null,
                phone: r.phone || null,
              })),
          },
        }),
      ),
    "People saved",
    onDone,
    ["supplier-contacts"],
  );
  const FIELDS = [
    ["name", "Name", "text"],
    ["job_role", "Role", "text"],
    ["email", "Email", "email"],
    ["phone", "Phone", "tel"],
  ] as const;
  return (
    <form
      className="grid gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      {rows.map((r, i) => (
        <fieldset key={i} className="grid gap-3 border-b pb-4 sm:grid-cols-2">
          <legend className="mb-1 font-medium">Person {i + 1}</legend>
          {FIELDS.map(([name, label, type]) => (
            <Field key={name} label={label}>
              <Input
                type={type}
                maxLength={80}
                value={r[name]}
                onChange={(e) => setRows((all) => all.map((x, j) => (j === i ? { ...x, [name]: e.target.value } : x)))}
              />
            </Field>
          ))}
        </fieldset>
      ))}
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Save people
      </Button>
    </form>
  );
}
