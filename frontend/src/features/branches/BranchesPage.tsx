import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, applyFieldErrors } from "@/components/ui/form";
import { Badge, DataTable, LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { useCan, useScope } from "@/security/session";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { usePaged } from "@/services/paged";

type Branch = Schemas["BranchOut"];

const schema = z.object({
  code: z
    .string()
    .trim()
    .toUpperCase()
    .regex(/^[A-Z0-9-]{2,12}$/, "Use 2 to 12 letters, digits or hyphens"),
  name: z.string().trim().min(2, "Enter a name").max(120, "Use a shorter name"),
  town: z.string().trim().max(120, "Use a shorter name"),
  is_active: z.boolean(),
});

export default function BranchesPage() {
  const scope = useScope();
  const can = useCan();
  const [editing, setEditing] = useState<Branch | "new">();
  const query = usePaged(scope("branches"), (cursor) =>
    call(api.GET("/api/v1/branches", { params: { query: { cursor } } })),
  );
  return (
    <>
      <PageHeader
        title="Branches"
        description="Roles can be limited to a branch, so a branch lead manages only their own."
        action={can("branch:create") && <Button onClick={() => setEditing("new")}>Add branch</Button>}
      />
      <QueryState
        query={query}
        isEmpty={query.rows.length === 0}
        empty="No branches yet. Add the first one to start limiting roles by branch."
      >
        <DataTable
          caption="Branches"
          rows={query.rows}
          rowKey={(b) => b.id}
          columns={[
            { header: "Code", cell: (b) => <strong>{b.code}</strong> },
            { header: "Name", cell: (b) => b.name },
            { header: "Town", cell: (b) => b.town ?? <span className="text-muted">Not set</span> },
            {
              header: "Status",
              cell: (b) => (b.is_active ? <Badge tone="good">Active</Badge> : <Badge>Archived</Badge>),
            },
            {
              header: "Actions",
              cell: (b) =>
                can("branch:update", b.id) && (
                  <Button variant="link" onClick={() => setEditing(b)} aria-label={`Edit ${b.name}`}>
                    Edit
                  </Button>
                ),
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog
        open={editing !== undefined}
        onOpenChange={() => setEditing(undefined)}
        title={editing === "new" ? "Add branch" : "Edit branch"}
      >
        {editing && (
          <BranchForm branch={editing === "new" ? undefined : editing} onDone={() => setEditing(undefined)} />
        )}
      </Dialog>
    </>
  );
}

function BranchForm({ branch, onDone }: { branch?: Branch; onDone: () => void }) {
  const client = useQueryClient();
  const scope = useScope();
  const [key] = useState(newIdempotencyKey);
  const form = useForm({
    resolver: zodResolver(schema),
    defaultValues: {
      code: branch?.code ?? "",
      name: branch?.name ?? "",
      town: branch?.town ?? "",
      is_active: branch?.is_active ?? true,
    },
  });
  const { errors, isDirty } = form.formState;
  const save = useMutation({
    mutationFn: ({ code, name, town, is_active }: z.output<typeof schema>) =>
      branch
        ? call(
            api.PATCH("/api/v1/branches/{branch_id}", {
              params: { path: { branch_id: branch.id } },
              body: { name, town: town || null, is_active, version: branch.version },
            }),
          )
        : call(
            api.POST("/api/v1/branches", {
              params: { header: { "Idempotency-Key": key } },
              body: { code, name, town: town || null },
            }),
          ),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: scope("branches") });
      toast.success(branch ? "Branch saved" : "Branch added");
      onDone();
    },
    onError: (e) => applyFieldErrors(e, ["code", "name", "town"], form.setError),
  });
  return (
    <form noValidate className="grid gap-4" onSubmit={form.handleSubmit((v) => save.mutate(v))}>
      <Field label="Code" hint="Short and unique, such as NBO" error={errors.code?.message}>
        <Input disabled={!!branch} autoCapitalize="characters" {...form.register("code")} />
      </Field>
      <Field label="Name" error={errors.name?.message}>
        <Input {...form.register("name")} />
      </Field>
      <Field label="Town (optional)" error={errors.town?.message}>
        <Input {...form.register("town")} />
      </Field>
      {branch && (
        <label className="flex min-h-10 items-center gap-3">
          <input type="checkbox" className="size-5 accent-teal" {...form.register("is_active")} />
          Active
        </label>
      )}
      <FormError error={save.error} />
      <Button type="submit" pending={save.isPending} disabled={!!branch && !isDirty}>
        {branch ? "Save branch" : "Add branch"}
      </Button>
    </form>
  );
}
