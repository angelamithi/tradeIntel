import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { Button } from "@/components/ui/button";
import { Field, FormError, Textarea } from "@/components/ui/form";
import { LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { formatDateTime } from "@/components/utils";
import { useCan, useScope, useTenant } from "@/security/session";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { usePaged } from "@/services/paged";
import { AnswerView } from "./AnswerView";

type Agent = Schemas["AskIn"]["agent"];
type Request = Schemas["AiRequestOut"];

const AGENTS: Record<Agent, [string, string]> = {
  business_assistant: ["Which products deserve attention", "Which products look most promising, and what is still unknown?",],
  market_intelligence: ["What surveys say", "What do buyers pay for microfibre cloths?"],
  finance_assistant: ["Profit and money", "How did we do this month, and what do we owe?"],
  sales_assistant: ["Sales and customers", "What did we sell this month, and who is late with paying?"],
  inventory_planning: ["Stock", "What is running low, and what is already ordered?"],
  import_planning: ["Orders and shipments", "What is on its way, and which costs are still missing?"],
  supplier_comparison: ["Supplier offers", "Which offer for packing tape has the lowest landed cost?"],
};

const UNAVAILABLE: Record<string, string> = {
  switched_off: "The assistant is switched off for everyone at the moment.",
  not_configured: "The assistant is not set up on this server.",
  not_enabled: "Your organisation has not turned the assistant on.",
  limit_reached: "This month's limit is used up. It starts again on the first of next month.",
};

const FAILURES: Record<string, string> = {
  access_changed: "Your access changed while the question was being answered.",
  ai_switched_off: "The assistant was switched off meanwhile.",
  ai_not_enabled: "Your organisation turned the assistant off meanwhile.",
  too_long: "The question needed more reading than allowed. Ask about one product.",
  no_answer: "The assistant did not reach an answer. Try asking about one product.",
  timed_out: "This took too long. Try again.",
  provider_busy: "The AI service is busy. Try again in a few minutes.",
};

export default function AssistantPage() {
  const scope = useScope();
  const query = useQuery({ queryKey: scope("ai", "status"), queryFn: () => call(api.GET("/api/v1/ai/status")), });
  const s = query.data;
  return (
    <>
      <PageHeader
        title="Assistant"
        description="Answers from your own records. It can read what you may see and cannot change anything. Only you see your questions."
      />
      {s?.is_sandbox && (
        <p className="mb-5 max-w-3xl rounded-md bg-amber-tint px-4 py-3 text-amber">
          Sandbox. No AI model is connected, and nothing leaves this server. It shows how answers will look, but does not read your
          question.
        </p>
      )}
      <QueryState query={query}>
        {s && (s.available ? <Ask status={s} /> : <Unavailable reason={s.reason ?? ""} />)}
        <History />
      </QueryState>
    </>
  );
}

function Unavailable({ reason }: { reason: string }) {
  const can = useCan();
  return (
    <div className="max-w-3xl rounded-md bg-mist px-5 py-6">
      <p>{UNAVAILABLE[reason] ?? "The assistant is not available."}</p>
      {can("ai:manage") && ["not_enabled", "limit_reached"].includes(reason) && (
        <Link to="/settings" className="mt-2 inline-block text-teal underline underline-offset-3">
          Go to settings
        </Link>
      )}
    </div>
  );
}

function Ask({ status }: { status: Schemas["AiStatus"] }) {
  const client = useQueryClient();
  const scope = useScope();
  const agents = status.agents as Agent[];
  const [agent, setAgent] = useState<Agent | undefined>(agents.includes("business_assistant") ? "business_assistant" : agents[0],);
  const [question, setQuestion] = useState("");
  const [key, setKey] = useState(newIdempotencyKey);
  const ask = useMutation({
    mutationFn: (chosen: Agent) =>
      call(
        api.POST("/api/v1/ai/requests", {
          params: { header: { "Idempotency-Key": key } },
          body: { agent: chosen, question },
        }),
      ),
    onSuccess: async () => {
      setQuestion("");
      setKey(newIdempotencyKey());
      await client.invalidateQueries({ queryKey: scope("ai") });
    },
  });
  if (!agent) return ( <p className="rounded-md bg-mist px-5 py-6 text-muted">Your role has no records the assistant works with.</p>
    );
  return (
    <form
      className="grid max-w-3xl gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        ask.mutate(agent);
      }}
    >
      <fieldset>
        <legend className="mb-2 font-medium">About</legend>
        <div className="flex flex-wrap gap-2">
          {agents.map((a) => (
            <label
              key={a}
              className="flex min-h-10 cursor-pointer items-center gap-2 rounded-md border px-3 has-checked:border-teal has-checked:bg-teal-tint has-focus-visible:outline-2 has-focus-visible:outline-teal"
            >
              <input type="radio" name="agent" className="accent-teal" checked={agent === a} onChange={() => setAgent(a)} />
              {AGENTS[a][0]}
            </label>
          ))}
        </div>
      </fieldset>
      <Field label="Question" hint={`For example: ${AGENTS[agent][1]} Leave out names and phone numbers of people.`}>
        <Textarea required minLength={3} maxLength={1000} value={question} onChange={(e) => setQuestion(e.target.value)} />
      </Field>
      <FormError error={ask.error} />
      <div className="flex flex-wrap items-center gap-4">
        <Button type="submit" pending={ask.isPending}>
          Ask
        </Button>
        <span className="text-sm text-muted">
          {Math.round((100 * status.tokens_used) / Math.max(status.monthly_token_limit, 1))}% of this month's limit used
        </span>
      </div>
    </form>
  );
}

function History() {
  const client = useQueryClient();
  const scope = useScope();
  const query = usePaged(scope("ai", "requests"), (cursor) =>
    call(api.GET("/api/v1/ai/requests", { params: { query: { cursor, limit: 10 } }, }),),
  );
  const open = query.rows.some((r) => r.status === "queued" || r.status === "running");
  // Look again every two seconds, but only while something is being answered.
  useQuery({
    queryKey: scope("ai-poll"),
    queryFn: async () => {
      await client.invalidateQueries({ queryKey: scope("ai") });
      return Date.now();
    },
    enabled: open,
    refetchInterval: 2000,
    staleTime: 0,
  });
  return (
    <section className="mt-10 max-w-3xl">
      <h2 className="mb-3 text-lg">Your questions</h2>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="You have not asked anything yet. Questions are deleted after 90 days.">
        <ul className="grid gap-8" aria-live="polite">
          {query.rows.map((r) => (
            <Entry key={r.id} request={r} />
          ))}
        </ul>
        <LoadMore query={query} />
      </QueryState>
    </section>
  );
}

function Entry({ request: r }: { request: Request }) {
  const { timezone } = useTenant();
  return (
    <li className="border-t pt-4">
      <h3 className="break-words">{r.question}</h3>
      <p className="mb-3 text-sm text-muted">
        {AGENTS[r.agent as Agent]?.[0]}, {formatDateTime(r.created_at, timezone)}
        {r.provider === "sandbox" && ", sandbox"}
      </p>
      {r.status === "failed" ? (
        <p className="text-red">{FAILURES[r.failure ?? ""] ?? "The question could not be answered. Try again later."}</p>
      ) : r.result ? (
        <AnswerView result={r.result} />
      ) : (
        <p role="status" className="text-muted">
          Reading your records
        </p>
      )}
    </li>
  );
}
