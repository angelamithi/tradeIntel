import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Badge, DataTable, PageHeader, QueryState } from "@/components/ui/page";
import { formatDateTime } from "@/components/utils";
import { useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { CHECKS, count, since, size } from "./labels";
import { Row } from "./parts";

export default function HealthPage() {
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("platform", "health"),
    queryFn: () => call(api.GET("/api/v1/platform/health")),
    refetchInterval: 30_000,
  });
  return (
    <>
      <PageHeader title="Health" description="Whether the system does its work. Looks again every 30 seconds." />
      <QueryState query={query}>{query.data && <Health health={query.data} />}</QueryState>
    </>
  );
}

function Health({ health: h }: { health: Schemas["HealthOut"] }) {
  const parts: [string, boolean, string][] = [
    ["Database", true, "Answers"],
    ["Sessions", h.redis_state, h.redis_state ? "Answers" : "Nobody can sign in"],
    ["Cache", h.redis_cache, h.redis_cache ? "Answers" : "Slower, nothing is lost"],
    ...h.checks.map((c): [string, boolean, string] => {
      const [name, broken] = CHECKS[c.name] ?? [c.name, "Late"];
      if (!c.ok_at) return [name, !c.late, "It never happened yet"];
      return [name, !c.late, `${c.late ? `${broken}. ` : ""}Last ${since(c.ok_at)} ago`];
    }),
  ];
  const bad = parts.filter(([, ok]) => !ok).length + (h.queue_dead > 0 ? 1 : 0);
  return (
    <>
      <p role="status" className={`mb-6 max-w-2xl rounded-md px-4 py-3 font-medium ${bad ? "bg-red-tint text-red" : "bg-teal-tint text-teal-dark"}`}>
        {bad === 0 ? "Everything works." : bad === 1 ? "One thing needs attention." : `${bad} things need attention.`}
      </p>
      <dl className="mb-8 max-w-2xl border-t">
        {parts.map(([name, ok, text]) => (
          <Row key={name} label={name}>
            <Badge tone={ok ? "good" : "bad"}>{ok ? "Works" : "Attention"}</Badge> <span className="ml-1">{text}</span>
          </Row>
        ))}
        <Row label="Waiting events">
          {count(h.queue_waiting)}
          {h.queue_oldest && `, the oldest for ${since(h.queue_oldest)}`}
        </Row>
      </dl>
      <GivenUp number={h.queue_dead} />
      <h2 className="mt-8 mb-3 text-lg">Size</h2>
      <dl className="max-w-2xl border-t">
        <Row label="Release">{h.release}</Row>
        <Row label="People">{count(h.active_members)}</Row>
        <Row label="Files">{size(h.file_bytes)}</Row>
        <Row label="Database">{size(h.database_bytes)}</Row>
        <Row label="Assistant">{count(h.ai_tokens)} tokens this month</Row>
      </dl>
    </>
  );
}

function GivenUp({ number }: { number: number }) {
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("platform", "dead-events", number),
    queryFn: () => call(api.GET("/api/v1/platform/dead-events")),
    enabled: number > 0,
  });
  const retry = useAction(
    (id: string) => call(api.POST("/api/v1/platform/dead-events/{event_id}/retry", { params: { path: { event_id: id } } })),
    "It is tried again",
    undefined,
    ["platform"],
  );
  if (number === 0) return null;
  return (
    <section>
      <h2 className="mb-1 text-lg">Events that were given up</h2>
      <p className="mb-3 max-w-prose text-muted">Tried several times without success, such as a mail that could not be sent. Remove the cause first.</p>
      <QueryState query={query}>
        <DataTable
          caption="Events that were given up"
          rows={query.data ?? []}
          rowKey={(e) => e.id}
          columns={[
            { header: "Event", cell: (e) => <strong>{e.event_type}</strong> },
            { header: "Error", cell: (e) => e.last_error ?? "Unknown" },
            { header: "Tried", cell: (e) => `${e.attempts} times` },
            { header: "Since", cell: (e) => formatDateTime(e.created_at) },
            {
              header: "",
              cell: (e) => (
                <Button size="sm" variant="secondary" pending={retry.isPending && retry.variables === e.id} onClick={() => retry.mutate(e.id)}>
                  Try again
                </Button>
              ),
            },
          ]}
        />
      </QueryState>
    </section>
  );
}
