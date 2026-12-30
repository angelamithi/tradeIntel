import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Badge, LoadMore, QueryState } from "@/components/ui/page";
import { formatDateTime } from "@/components/utils";
import { Form } from "@/features/finance/forms";
import { AREAS, type Area, SUPPORT } from "@/features/platform/labels";
import { Checks } from "@/features/platform/parts";
import { useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { usePaged } from "@/services/paged";

type Access = Schemas["SupportOut"];

export function SupportRequests() {
  const scope = useScope();
  const [deciding, setDeciding] = useState<Access>();
  const query = usePaged(scope("support-access"), (cursor) =>
    call(api.GET("/api/v1/support-access", { params: { query: { cursor } } })),
  );
  const end = useAction(
    ({ id, refuse }: { id: string; refuse: boolean }) => {
      const path = { params: { path: { access_id: id } } };
      return call(
        refuse ? api.POST("/api/v1/support-access/{access_id}/refuse", path) : api.POST("/api/v1/support-access/{access_id}/end", path),
      );
    },
    "Saved",
    undefined,
    ["support-access"],
  );
  return (
    <div className="max-w-2xl">
      <p className="mb-4 max-w-prose text-muted">
        TradeIntel staff see nothing of your organisation unless you allow it, for chosen parts and at most 72 hours. They can look and never
        change anything. Telephone numbers, exact places, files and the assistant stay hidden. Each page they open is in your activity log.
      </p>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="Nobody asked to look.">
        <ul className="border-t">
          {query.rows.map((r) => {
            const [label, tone] = SUPPORT[r.status === "approved" && !r.is_active ? "ended" : r.status];
            return (
              <li key={r.id} className="grid gap-2 border-b py-4">
                <div>
                  <strong>{r.user_name}</strong> <Badge tone={tone}>{label}</Badge>
                  <p>{r.reason}</p>
                  <p className="text-sm text-muted">
                    {r.areas.map((a) => AREAS[a]).join(", ")}. Asked {formatDateTime(r.created_at)}
                    {r.is_active && r.expires_at && `. Ends ${formatDateTime(r.expires_at)}`}
                  </p>
                </div>
                {r.status === "requested" && (
                  <div className="flex gap-2">
                    <Button size="sm" onClick={() => setDeciding(r)}>
                      Decide what to show
                    </Button>
                    <Button size="sm" variant="secondary" pending={end.isPending} onClick={() => end.mutate({ id: r.id, refuse: true })}>
                      Refuse
                    </Button>
                  </div>
                )}
                {r.is_active && (
                  <Button
                    size="sm"
                    variant="danger"
                    className="justify-self-start"
                    pending={end.isPending}
                    onClick={() => end.mutate({ id: r.id, refuse: false })}
                  >
                    End access now
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
        <LoadMore query={query} />
      </QueryState>
      <Dialog
        open={!!deciding}
        onOpenChange={() => setDeciding(undefined)}
        title={`Let ${deciding?.user_name} look?`}
        description={`For ${deciding?.hours} hours from now. You can end it at any time.`}
      >
        {deciding && <Allow access={deciding} onDone={() => setDeciding(undefined)} />}
      </Dialog>
    </div>
  );
}

function Allow({ access: a, onDone }: { access: Access; onDone: () => void }) {
  const [areas, setAreas] = useState<Area[]>(a.areas);
  const allow = useAction(
    () =>
      call(api.POST("/api/v1/support-access/{access_id}/approve", { params: { path: { access_id: a.id } }, body: { areas } })),
    "Access allowed",
    onDone,
    ["support-access"],
  );
  return (
    <Form action={allow} submit="Allow looking">
      <p>{a.reason}</p>
      <Checks
        legend="What they may see"
        hint="Take away what is not needed"
        options={Object.fromEntries(a.areas.map((x) => [x, AREAS[x]])) as Partial<Record<Area, string>>}
        value={areas}
        onChange={setAreas}
      />
    </Form>
  );
}
