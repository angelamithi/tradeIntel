import {
  Activity,
  BookOpenText,
  Building2,
  ClipboardList,
  Factory,
  Handshake,
  HeartPulse,
  Layers,
  LayoutDashboard,
  LineChart,
  LogOut,
  type LucideIcon,
  Menu,
  MessageSquareText,
  Package,
  Plug,
  ReceiptText,
  Settings,
  Ship,
  ShoppingCart,
  ShieldCheck,
  Siren,
  Store,
  TrendingUp,
  Truck,
  UserRound,
  Wallet,
  Warehouse,
  Users,
} from "lucide-react";
import { useState } from "react";
import { Link, NavLink, Outlet, useNavigate } from "react-router";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { cn } from "@/components/utils";
import { isNative } from "@/native/platform";
import { unsentDrafts, wipeDevice } from "@/offline/store";
import { useMe, useResetSession } from "@/security/session";
import { type Me, api, call } from "@/services/api";
import { errorMessage } from "@/services/errors";
import { useUi } from "@/stores/ui";
import { Banners } from "./Banners";
import { Wordmark } from "./PlainLayout";

interface Item {
  to: string;
  label: string;
  icon: LucideIcon;
}

/** Only pages that exist and that this person can open. Later phases add their modules here. */
function navigation(me: Me): { tenant: Item[]; platform: Item[] } {
  const t = me.active_tenant;
  const can = (p: string) =>
    !!t && (t.permissions.includes(p) || Object.values(t.branch_permissions).some((b) => b.includes(p)));
  const tenant: [boolean, Item][] = [
    [!!t, { to: "/", label: "Overview", icon: LayoutDashboard }],
    [can("survey:create"), { to: "/field", label: "Surveys", icon: ClipboardList }],
    [can("survey:read_all"), { to: "/research", label: "Research", icon: LineChart }],
    [can("opportunity:read_all"), { to: "/opportunities", label: "Opportunities", icon: TrendingUp }],
    [can("supplier:read_cost"), { to: "/suppliers", label: "Suppliers", icon: Factory }],
    [
      [
        "purchase:read_cost",
        "purchase:manage",
        "purchase:approve",
        "purchase:receive",
        "requisition:create",
        "requisition:approve",
      ].some(can),
      { to: "/purchasing", label: "Purchasing", icon: ShoppingCart },
    ],
    [can("shipment:read_all") || can("customs:manage"), { to: "/shipments", label: "Shipments", icon: Ship }],
    [can("stock:read_all"), { to: "/stock", label: "Stock", icon: Warehouse }],
    [can("sale:read"), { to: "/sales", label: "Sales", icon: ReceiptText }],
    [can("delivery:manage") || can("sale:read"), { to: "/deliveries", label: "Deliveries", icon: Truck }],
    [
      ["accounting:read", "expense:create", "expense:approve", "payment:record", "receivable:record"].some(can),
      { to: "/money", label: "Money", icon: Wallet },
    ],
    [can("accounting:read"), { to: "/books", label: "Books", icon: BookOpenText }],
    [can("customer:read_own") || can("customer:read_all"), { to: "/customers", label: "Customers", icon: Handshake }],
    [can("catalogue:read_all"), { to: "/catalogue", label: "Catalogue", icon: Package }],
    [can("ai:use"), { to: "/assistant", label: "Assistant", icon: MessageSquareText }],
    [can("membership:read_all") || can("invitation:read_all"), { to: "/people", label: "People", icon: Users }],
    [can("branch:read_all"), { to: "/branches", label: "Branches", icon: Store }],
    [can("audit:read_all"), { to: "/activity", label: "Activity", icon: Activity }],
    [can("role:read_all"), { to: "/roles", label: "Roles", icon: ShieldCheck }],
    [can("connection:manage") || can("invoice:issue"), { to: "/connections", label: "Connections", icon: Plug }],
    [can("tenant:read_own"), { to: "/settings", label: "Settings", icon: Settings }],
  ];
  return {
    tenant: tenant.filter(([show]) => show).map(([, item]) => item),
    platform: me.is_platform_admin
      ? [
          { to: "/platform", label: "Organisations", icon: Building2 },
          { to: "/platform/health", label: "Health", icon: HeartPulse },
          { to: "/platform/incidents", label: "Incidents", icon: Siren },
          { to: "/platform/plans", label: "Plans", icon: Layers },
          { to: "/platform/activity", label: "Platform activity", icon: Activity, },
        ]
      : [],
  };
}

function SideLink({ item, onClick }: { item: Item; onClick?: () => void }) {
  return (
    <NavLink
      to={item.to}
      end={item.to === "/" || item.to === "/platform"}
      onClick={onClick}
      className={({ isActive }) =>
        cn(
          "flex min-h-11 items-center gap-3 rounded-md px-3 font-medium text-white/80 hover:bg-white/10 hover:text-white md:min-h-10",
          isActive && "bg-white/15 text-white",
        )
      }
    >
      <item.icon className="size-4.5" aria-hidden />
      {item.label}
    </NavLink>
  );
}

function OrganisationPlate({ me }: { me: Me }) {
  const t = me.active_tenant;
  if (!t) return null;
  const body = (
    <>
      <span className="block text-[1.0625rem] leading-tight font-bold break-words text-navy">{t.name}</span>
      <span className="mt-0.5 block text-sm text-muted">{t.roles.join(", ")}</span>
    </>
  );
  return me.memberships.length > 1 ? (
    <Link to="/organisations" className="tag-plate block py-3 pr-3 pl-8 hover:brightness-95">
      {body}
      <span className="mt-1.5 block text-sm font-semibold text-teal">Switch organisation</span>
    </Link>
  ) : (
    <div className="tag-plate py-3 pr-3 pl-8">{body}</div>
  );
}

function MainMenu({ onNavigate }: { onNavigate?: () => void }) {
  const me = useMe();
  const nav = navigation(me);
  const reset = useResetSession();
  const navigate = useNavigate();

  const [unsent, setUnsent] = useState<number>();

  /** Signing out deletes everything stored on this device, so unsent surveys need a decision first. */
  async function askToSignOut() {
    const tenant = me.active_tenant;
    const drafts = tenant
      ? await unsentDrafts({ userId: me.user.id, tenantId: tenant.id }).catch(() => [])
      : [];
    if (drafts.length > 0) setUnsent(drafts.length);
    else await signOut();
  }

  async function signOut() {
    try {
      await call(api.POST("/api/v1/auth/logout"));
      if (isNative) await (await import("@/native/tokens")).writeTokens(null);
      await wipeDevice().catch(() => toast.error("Data stored on this device could not be deleted"));
      await reset();
      await navigate("/login", { replace: true });
    } catch (error) {
      toast.error(errorMessage(error));
    }
  }

  return (
    <div className="flex grow flex-col gap-6">
      <OrganisationPlate me={me} />
      {nav.tenant.length > 0 && (
        <nav aria-label="Workspace" className="grid gap-0.5">
          {nav.tenant.map((i) => (
            <SideLink key={i.to} item={i} onClick={onNavigate} />
          ))}
        </nav>
      )}
      {nav.platform.length > 0 && (
        <nav aria-label="Platform administration" className="grid gap-0.5">
          <p className="px-3 pb-1 text-sm text-white/70">Platform administration</p>
          {nav.platform.map((i) => (
            <SideLink key={i.to} item={i} onClick={onNavigate} />
          ))}
        </nav>
      )}
      <div className="mt-auto grid gap-0.5 border-t border-white/20 pt-3">
        <SideLink item={{ to: "/account", label: me.user.full_name, icon: UserRound }} onClick={onNavigate} />
        <button
          type="button"
          onClick={askToSignOut}
          className="flex min-h-11 cursor-pointer items-center gap-3 rounded-md px-3 font-medium text-white/80 hover:bg-white/10 hover:text-white md:min-h-10"
        >
          <LogOut className="size-4.5" aria-hidden />
          Sign out
        </button>
      </div>
      <Dialog
        open={unsent !== undefined}
        onOpenChange={() => setUnsent(undefined)}
        title={unsent === 1 ? "One survey was not sent" : `${unsent} surveys were not sent`}
        description="Signing out deletes them from this device."
      >
        <div className="flex flex-wrap gap-3">
          <Button asChild>
            <Link
              to="/field"
              onClick={() => {
                setUnsent(undefined);
                onNavigate?.();
              }}
            >
              Go to surveys
            </Link>
          </Button>
          <Button variant="danger" onClick={signOut}>
            Delete and sign out
          </Button>
        </div>
      </Dialog>
    </div>
  );
}

export function AppShell() {
  const me = useMe();
  const { menuOpen, setMenuOpen } = useUi();
  const nav = navigation(me);
  const primary = [...nav.tenant, ...nav.platform].slice(0, 4);
  return (
    <div className="min-h-dvh md:grid md:grid-cols-[17rem_1fr]">
      <a
        href="#content"
        className="sr-only z-50 bg-white p-3 focus:not-sr-only focus:absolute focus:top-2 focus:left-2"
      >
        Skip to content
      </a>
      <aside className="on-navy sticky top-0 hidden h-dvh flex-col gap-6 overflow-y-auto bg-navy p-4 text-white md:flex">
        <Wordmark />
        <MainMenu />
      </aside>
      <header className="on-navy flex items-center justify-between gap-3 bg-navy px-4 py-3 text-white md:hidden">
        <Wordmark />
        {me.active_tenant && (
          <span className="tag-plate max-w-[55vw] truncate py-1.5 pr-3 pl-7 text-sm font-bold text-navy">
            {me.active_tenant.name}
          </span>
        )}
      </header>
      <div className="min-w-0">
        <Banners />
        <main id="content" className="w-full max-w-6xl px-4 pt-6 pb-28 md:px-10 md:py-9">
          <Outlet />
        </main>
      </div>
      <nav
        aria-label="Main"
        className="fixed inset-x-0 bottom-0 z-30 flex border-t bg-white pb-[env(safe-area-inset-bottom)] md:hidden"
      >
        {primary.map((i) => (
          <NavLink
            key={i.to}
            to={i.to}
            end={i.to === "/" || i.to === "/platform"}
            className={({ isActive }) =>
              cn("grid min-h-15 flex-1 place-content-center justify-items-center gap-0.5 text-xs text-muted", isActive && "font-semibold text-teal",)
            }
          >
            <i.icon className="size-5" aria-hidden />
            {i.label}
          </NavLink>
        ))}
        <button
          type="button"
          onClick={() => setMenuOpen(true)}
          className="grid min-h-15 flex-1 cursor-pointer place-content-center justify-items-center gap-0.5 text-xs text-muted"
        >
          <Menu className="size-5" aria-hidden />
          Menu
        </button>
      </nav>
      <Dialog open={menuOpen} onOpenChange={setMenuOpen} title="Menu">
        <div className="on-navy -mx-5 -mb-5 flex bg-navy p-4 text-white">
          <MainMenu onNavigate={() => setMenuOpen(false)} />
        </div>
      </Dialog>
    </div>
  );
}
