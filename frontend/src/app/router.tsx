import { type RouteObject, createBrowserRouter } from "react-router";
import { AppShell } from "@/layouts/AppShell";
import { FieldGate } from "@/layouts/FieldGate";
import { NotFound, RequirePlatform, RequireSession, RequireTenant, RouteError } from "@/layouts/guards";

/** Each page is its own chunk, so a marketer on a phone does not download the platform console. */
const page = (load: () => Promise<{ default: React.ComponentType }>): Pick<RouteObject, "lazy"> => ({
  lazy: async () => ({ Component: (await load()).default }),
});

export const router = createBrowserRouter([
  {
    ErrorBoundary: RouteError,
    HydrateFallback: () => null,
    children: [
      { path: "/login", ...page(() => import("@/features/auth/LoginPage")) },
      { path: "/forgot-password", ...page(() => import("@/features/auth/ForgotPasswordPage")), },
      { path: "/reset-password", ...page(() => import("@/features/auth/ResetPasswordPage")), },
      { path: "/accept-invitation", ...page(() => import("@/features/auth/AcceptInvitationPage")), },
      {
        path: "/field",
        Component: FieldGate,
        children: [
          { index: true, ...page(() => import("@/features/field/FieldHome")) },
          { path: "surveys/:id", ...page(() => import("@/features/field/SurveyPage")), },
        ],
      },
      {
        Component: RequireSession,
        children: [
          { path: "/organisations", ...page(() => import("@/features/auth/OrganisationsPage")), },
          {
            Component: AppShell,
            children: [
              { path: "/account", ...page(() => import("@/features/account/AccountPage")), },
              { path: "/leaving", ...page(() => import("@/features/leaving/LeavingPage")) },
              {
                Component: RequireTenant,
                children: [
                  { index: true, ...page(() => import("@/features/overview/OverviewPage")), },
                  { path: "/customers", ...page(() => import("@/features/customers/CustomersPage")), },
                  { path: "/customers/:id", ...page(() => import("@/features/customers/CustomerPage")), },
                  { path: "/research", ...page(() => import("@/features/research/ResearchPage")), },
                  { path: "/research/:id", ...page(() => import("@/features/research/SurveyDetailPage")), },
                  { path: "/opportunities", ...page(() => import("@/features/opportunities/OpportunitiesPage")), },
                  { path: "/opportunities/:id", ...page(() => import("@/features/opportunities/OpportunityPage")), },
                  { path: "/suppliers", ...page(() => import("@/features/sourcing/SuppliersPage")),
                  },
                  {
                    path: "/suppliers/:id",
                    ...page(() => import("@/features/sourcing/SupplierPage")),
                  },
                  {
                    path: "/purchasing",
                    ...page(() => import("@/features/purchasing/PurchasingPage")),
                  },
                  {
                    path: "/purchasing/:id",
                    ...page(() => import("@/features/purchasing/OrderPage")),
                  },
                  {
                    path: "/shipments",
                    ...page(() => import("@/features/imports/ShipmentsPage")),
                  },
                  {
                    path: "/shipments/:id",
                    ...page(() => import("@/features/imports/ShipmentPage")), },
                  { path: "/sales", ...page(() => import("@/features/sales/SalesPage")) },
                  { path: "/sales/orders/:id", ...page(() => import("@/features/sales/SalesOrderPage")) },
                  { path: "/sales/quotations/:id", ...page(() => import("@/features/sales/QuotationPage")) },
                  { path: "/sales/invoices/:id", ...page(() => import("@/features/sales/InvoicePage")) },
                  { path: "/deliveries", ...page(() => import("@/features/sales/DeliveriesPage")) },
                  { path: "/deliveries/:id", ...page(() => import("@/features/sales/DeliveryPage")) },
                  { path: "/money", ...page(() => import("@/features/finance/MoneyPage")) },
                  { path: "/books", ...page(() => import("@/features/finance/BooksPage")) },
                  { path: "/connections", ...page(() => import("@/features/connections/ConnectionsPage")) },
                  { path: "/prices", ...page(() => import("@/features/sales/PricesPage")) },
                  { path: "/stock", ...page(() => import("@/features/stock/StockPage")) },
                  { path: "/stock/:id", ...page(() => import("@/features/stock/ProductStockPage")) },
                  { path: "/transfers/:id", ...page(() => import("@/features/stock/TransferPage")) },
                  { path: "/counts/:id", ...page(() => import("@/features/stock/CountPage")) },
                  { path: "/warehouses", ...page(() => import("@/features/stock/WarehousesPage")) },
                  { path: "/assistant", ...page(() => import("@/features/assistant/AssistantPage")), },
                  { path: "/catalogue", ...page(() => import("@/features/catalogue/CataloguePage")), },
                  { path: "/catalogue/:id", ...page(() => import("@/features/catalogue/ProductPage")), },
                  { path: "/people", ...page(() => import("@/features/people/PeoplePage")), },
                  { path: "/roles", ...page(() => import("@/features/roles/RolesPage")), },
                  { path: "/branches", ...page(() => import("@/features/branches/BranchesPage")), },
                  { path: "/activity", ...page(() => import("@/features/audit/ActivityPage")), },
                  { path: "/settings", ...page(() => import("@/features/settings/SettingsPage")), },
                ],
              },
              {
                path: "/platform",
                Component: RequirePlatform,
                children: [
                  { index: true, ...page(() => import("@/features/platform/TenantsPage")), },
                  { path: "tenants/:id", ...page(() => import("@/features/platform/TenantPage")), },
                  { path: "plans", ...page(() => import("@/features/platform/PlansPage")) },
                  { path: "health", ...page(() => import("@/features/platform/HealthPage")) },
                  { path: "incidents", ...page(() => import("@/features/platform/IncidentsPage")) },
                  { path: "activity", ...page(() => import("@/features/platform/PlatformActivityPage")), },
                ],
              },
            ],
          },
        ],
      },
      { path: "*", Component: NotFound },
    ],
  },
]);
