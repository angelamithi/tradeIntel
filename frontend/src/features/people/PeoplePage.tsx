import { useSearchParams } from "react-router";
import { PageHeader } from "@/components/ui/page";
import { cn } from "@/components/utils";
import { useCan } from "@/security/session";
import { InvitationsPanel, InviteButton } from "./Invitations";
import { MembersPanel } from "./Members";

export default function PeoplePage() {
  const can = useCan();
  const [params, setParams] = useSearchParams();
  const tabs = [
    can("membership:read_all") && (["members", "Members"] as const),
    can("invitation:read_all") && (["invitations", "Invitations"] as const),
  ].filter((t) => t !== false);
  const requested = params.get("tab");
  const current = tabs.find(([id]) => id === requested)?.[0] ?? tabs[0]?.[0];
  return (
    <>
      <PageHeader
        title="People"
        description="Who can work in this organisation, and what they can do."
        action={can("invitation:create") && can("role:read_all") && <InviteButton />}
      />
      {tabs.length > 1 && (
        <nav aria-label="People" className="mb-5 flex gap-6 border-b">
          {tabs.map(([id, label]) => (
            <button
              key={id}
              type="button"
              aria-current={current === id ? "page" : undefined}
              onClick={() => setParams({ tab: id }, { replace: true })}
              className={cn(
                "-mb-px min-h-11 cursor-pointer border-b-3 border-transparent font-medium text-muted hover:text-ink",
                current === id && "border-teal text-ink",
              )}
            >
              {label}
            </button>
          ))}
        </nav>
      )}
      {current === "members" && <MembersPanel />}
      {current === "invitations" && <InvitationsPanel />}
    </>
  );
}
