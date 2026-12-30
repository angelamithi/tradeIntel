import { useQuery } from "@tanstack/react-query";
import { Download, Paperclip } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { formatDate } from "@/components/utils";
import { useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { errorMessage } from "@/services/errors";
import { ReasonDialog } from "./ReasonDialog";
import { Button } from "./ui/button";
import { Dialog } from "./ui/dialog";
import { Field, FormError, Input, Select } from "./ui/form";
import { Badge, QueryState } from "./ui/page";

type Owner = Schemas["DocumentIn"]["owner"];
type Kind = Schemas["DocumentIn"]["kind"];
type Doc = Schemas["DocumentOut"];

const KINDS: Record<Kind, string> = {
  invoice: "Invoice",
  proforma: "Proforma invoice",
  quotation: "Quotation",
  packing_list: "Packing list",
  transport_document: "Bill of lading or waybill",
  customs_entry: "Customs entry",
  certificate: "Certificate",
  insurance: "Insurance",
  payment_proof: "Proof of payment",
  photo: "Photo",
  other: "Other",
};
const FINDINGS: Record<string, string> = {
  malware: "a virus was found",
  script: "it contains a script",
  starts_programs: "it tries to start programs",
  embedded_file: "another file is hidden inside",
  embedded_media: "it contains active media",
  dynamic_form: "it contains an active form",
  sends_data: "it can send data elsewhere",
  encrypted: "it is protected by a password, so it cannot be checked",
  damaged: "it is damaged",
  too_complex: "it could not be checked",
};
const LIMIT = 5 * 1024 * 1024;

export function Documents({ owner, id, editable }: { owner: Owner; id: string; editable: boolean }) {
  const scope = useScope();
  const { timezone } = useTenant();
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<Doc>();
  const query = useQuery({
    queryKey: scope("documents", owner, id),
    queryFn: () =>
      call(
        api.GET("/api/v1/documents", {
          params: { query: { owner, owner_id: id } },
        }),
      ),
    refetchInterval: (q) => (q.state.data?.some((d) => d.status === "checking") ? 3000 : false),
  });
  const remove = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/documents/{document_id}/remove", {
          params: { path: { document_id: removing?.id ?? "" } },
          body: { reason },
        }),
      ),
    "File removed",
    () => setRemoving(undefined),
    ["documents"],
  );

  async function open(d: Doc) {
    try {
      const blob = await call(
        api.GET("/api/v1/documents/{document_id}/content", {
          params: { path: { document_id: d.id } },
          parseAs: "blob",
        }),
      );
      const url = URL.createObjectURL(blob as unknown as Blob);
      const name = d.title.replace(/[^\p{L}\p{N} _.-]+/gu, "") + (d.media_type === "application/pdf" ? ".pdf" : ".jpg");
      Object.assign(document.createElement("a"), {
        href: url,
        download: name,
      }).click();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
    } catch (error) {
      toast.error(errorMessage(error));
    }
  }

  return (
    <>
      <QueryState query={query} isEmpty={query.data?.length === 0} empty="No files yet.">
        <ul className="border-t">
          {query.data?.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-b py-3">
              <div>
                <strong className="font-medium">{d.title}</strong>
                <span className="block text-sm text-muted">
                  {KINDS[d.kind as Kind]}, added {formatDate(d.created_at, timezone)} by {d.uploaded_by_name}
                </span>
                {d.status === "blocked" && (
                  <span className="block text-sm text-red">
                    Blocked and deleted: {FINDINGS[d.finding ?? ""] ?? "it may be harmful"}
                  </span>
                )}
                {d.status === "unscanned" && (
                  <span className="block text-sm text-amber">
                    Not scanned for viruses. Open it only if you trust the sender.
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2">
                {d.status === "checking" && <Badge tone="warn">Being checked</Badge>}
                {(d.status === "clean" || d.status === "unscanned") && (
                  <Button variant="secondary" size="sm" onClick={() => open(d)} aria-label={`Download ${d.title}`}>
                    <Download aria-hidden /> Download
                  </Button>
                )}
                {editable && (
                  <Button variant="ghost" size="sm" onClick={() => setRemoving(d)} aria-label={`Remove ${d.title}`}>
                    Remove
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ul>
      </QueryState>
      {editable && (
        <Button variant="secondary" className="mt-3" onClick={() => setAdding(true)}>
          <Paperclip aria-hidden /> Add file
        </Button>
      )}
      <Dialog open={adding} onOpenChange={setAdding} title="Add file" description="PDF, JPEG, PNG or WebP, up to 5 MB.">
        <Upload owner={owner} id={id} onDone={() => setAdding(false)} />
      </Dialog>
      <ReasonDialog
        open={!!removing}
        onClose={() => setRemoving(undefined)}
        title="Remove file"
        description={removing?.title}
        confirm="Remove file"
        danger
        action={remove}
      />
    </>
  );
}

async function toBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let text = "";
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(text);
}

function Upload({ owner, id, onDone }: { owner: Owner; id: string; onDone: () => void }) {
  const [file, setFile] = useState<File>();
  const [kind, setKind] = useState<Kind>(owner === "delivery" ? "photo" : "invoice");
  const [title, setTitle] = useState("");
  const [documentId] = useState(() => crypto.randomUUID());
  const tooLarge = !!file && file.size > LIMIT;
  const add = useAction(
    async (f: File) =>
      call(
        api.POST("/api/v1/documents", {
          body: {
            id: documentId,
            owner,
            owner_id: id,
            kind,
            title,
            content: await toBase64(f),
          },
        }),
      ),
    "File added",
    onDone,
    ["documents"],
  );
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (file && !tooLarge) add.mutate(file);
      }}
    >
      <Field label="File" error={tooLarge ? "This file is larger than 5 MB" : undefined}>
        <Input
          type="file"
          required
          accept="application/pdf,image/jpeg,image/png,image/webp"
          className="py-1.5"
          onChange={(e) => {
            const chosen = e.target.files?.[0];
            setFile(chosen);
            if (chosen && !title) setTitle(chosen.name.replace(/\.\w+$/, "").slice(0, 120));
          }}
        />
      </Field>
      <Field label="What is it?">
        <Select value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
          {Object.entries(KINDS).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Title">
        <Input required minLength={2} maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} />
      </Field>
      <FormError error={add.error} />
      <Button type="submit" className="justify-self-start" pending={add.isPending} disabled={tooLarge}>
        Add file
      </Button>
    </form>
  );
}
