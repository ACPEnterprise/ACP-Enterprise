import { createBrowserRouter, type RouteObject } from "react-router";

import { ApplicationShell } from "../layout";
import { ProtectedRoute } from "../auth";
import { CommandCenterRouteGuard } from "../auth/CommandCenterRouteGuard";
import { TechnicianRouteGuard } from "../features/technician/TechnicianRouteGuard";
import {
  accountsPayableHandle,
  accountSecurityHandle,
  accountingHandle,
  bankingHandle,
  financialReportsHandle,
  qboMigrationHandle,
  qboCutoverHandle,
  accountingCloseHandle,
  businessEconomicsHandle,
  economicsAdministrationHandle,
  luminaryHandle,
  administrationHandle,
  factoryControlHandle,
  auditHandle,
  dataQualityHandle,
  reportsHandle,
  operatorGuideHandle,
  ownerOperationsHandle,
  appointmentsHandle,
  commandCenterHandle,
  customerDetailHandle,
  customersHandle,
  dispatchHandle,
  engineeringHandle,
  estimatesHandle,
  inventoryHandle,
  assetsHandle,
  purchasingHandle,
  invoicesHandle,
  paymentsHandle,
  payrollHandle,
  pipelineHandle,
  marketingProviderConnectionsHandle,
  revenueCycleHandle,
  jobsHandle,
  liaHandle,
  missionControlHandle,
  missionControlMetricHandle,
  onboardingHandle,
  notFoundHandle,
  priceBookHandle,
  schedulingHandle,
  serviceAgreementsHandle,
  technicianHandle,
  workdayHandle,
  workforceHandle,
  salesDemoHandle,
} from "./routeMetadata";
import { RouteErrorBoundary } from "./RouteErrorBoundary";
import { RouteLoading } from "./RouteLoading";
import { ServiceBoardRedirect } from "./ServiceBoardRedirect";

export const appRoutes: RouteObject[] = [
  {
    path: "/activate",
    HydrateFallback: RouteLoading,
    lazy: async () => {
      const module = await import("../routes/ActivationRoute");
      return { Component: module.ActivationRoute };
    },
  },
  {
    path: "/login",
    HydrateFallback: RouteLoading,
    lazy: async () => {
      const module = await import("../routes/LoginRoute");
      return { Component: module.LoginRoute };
    },
  },
  {
    path: "/reset-password",
    HydrateFallback: RouteLoading,
    lazy: async () => {
      const module = await import("../routes/PasswordResetRoute");
      return { Component: module.PasswordResetRoute };
    },
  },
  {
    path: "/",
    Component: ProtectedRoute,
    HydrateFallback: RouteLoading,
    children: [
      {
        Component: ApplicationShell,
        ErrorBoundary: RouteErrorBoundary,
        children: [
          {
            index: true,
            lazy: async () => ({
              Component: (await import("../routes/AuthenticatedLandingRoute"))
                .AuthenticatedLandingRoute,
            }),
          },
          {
            path: "onboarding",
            handle: onboardingHandle,
            lazy: async () => ({
              Component: (await import("../routes/CommercialOnboardingRoute")).CommercialOnboardingRoute,
            }),
          },
          {
            path: "sales-demo",
            handle: salesDemoHandle,
            lazy: async () => ({ Component: (await import("../routes/SalesDemoRoute")).SalesDemoRoute }),
          },
          {
            path: "access-agreement",
            lazy: async () => ({ Component: (await import("../routes/AccessAgreementRoute")).AccessAgreementRoute }),
          },
          {
            path: "account/security",
            handle: accountSecurityHandle,
            lazy: async () => ({
              Component: (await import("../routes/AccountSecurityRoute")).AccountSecurityRoute,
            }),
          },
          {
            Component: CommandCenterRouteGuard,
            children: [
              {
                path: "command-center",
                handle: commandCenterHandle,
                lazy: async () => ({
                  Component: (await import("../routes/CommandCenterRoute"))
                    .CommandCenterRoute,
                }),
              },
            ],
          },
          {
            path: "lia",
            handle: liaHandle,
            lazy: async () => ({
              Component: (await import("../routes/LiaRoute")).LiaRoute,
            }),
          },
          {
            path: "mission-control",
            handle: missionControlHandle,
            lazy: async () => {
              const module = await import("../routes/MissionControlRoute");
              return { Component: module.MissionControlRoute };
            },
          },
          {
            path: "mission-control/drilldown",
            handle: missionControlMetricHandle,
            lazy: async () => ({
              Component: (await import("../routes/MissionControlMetricRoute")).MissionControlMetricRoute,
            }),
          },
          {
            path: "customers",
            handle: customersHandle,
            ErrorBoundary: RouteErrorBoundary,
            lazy: async () => {
              const module = await import("../routes/CustomersRoute");
              return { Component: module.CustomersRoute };
            },
          },
          {
            path: "customers/:customerId",
            handle: customerDetailHandle,
            ErrorBoundary: RouteErrorBoundary,
            lazy: async () => ({
              Component: (await import("../routes/CustomerDetailRoute"))
                .CustomerDetailRoute,
            }),
          },
          {
            path: "pipeline",
            handle: pipelineHandle,
            lazy: async () => ({
              Component: (await import("../routes/PipelineRoute"))
                .PipelineRoute,
            }),
          },
          {
            path: "marketing/provider-connections/google-ads",
            handle: marketingProviderConnectionsHandle,
            lazy: async () => ({
              Component: (
                await import("../routes/MarketingProviderConnectionsRoute")
              ).MarketingProviderConnectionsRoute,
            }),
          },
          {
            path: "service-agreements",
            handle: serviceAgreementsHandle,
            lazy: async () => ({
              Component: (await import("../routes/ServiceAgreementsRoute"))
                .ServiceAgreementsRoute,
            }),
          },
          {
            path: "scheduling",
            handle: schedulingHandle,
            Component: ServiceBoardRedirect,
          },
          {
            Component: TechnicianRouteGuard,
            children: [
              {
                path: "technician",
                handle: technicianHandle,
                lazy: async () => ({
                  Component: (await import("../routes/TechnicianRoute"))
                    .TechnicianRoute,
                }),
              },
              {
                path: "technician/schedule",
                handle: technicianHandle,
                lazy: async () => ({
                  Component: (await import("../routes/TechnicianRoute"))
                    .TechnicianRoute,
                }),
              },
              {
                path: "technician/jobs",
                handle: technicianHandle,
                lazy: async () => ({
                  Component: (await import("../routes/TechnicianRoute"))
                    .TechnicianRoute,
                }),
              },
              {
                path: "technician/jobs/:jobId",
                handle: technicianHandle,
                lazy: async () => ({
                  Component: (await import("../routes/TechnicianJobRoute"))
                    .TechnicianJobRoute,
                }),
              },
            ],
          },
          {
            path: "workday",
            handle: workdayHandle,
            lazy: async () => ({
              Component: (await import("../routes/WorkdayRoute")).WorkdayRoute,
            }),
          },
          {
            path: "employees",
            handle: workforceHandle,
            lazy: async () => ({
              Component: (await import("../routes/WorkforceRoute"))
                .WorkforceRoute,
            }),
          },
          {
            path: "dispatch",
            handle: dispatchHandle,
            lazy: async () => ({
              Component: (await import("../routes/SchedulingRoute"))
                .SchedulingRoute,
            }),
          },
          {
            path: "estimates",
            handle: estimatesHandle,
            lazy: async () => ({
              Component: (await import("../routes/EstimatesRoute"))
                .EstimatesRoute,
            }),
          },
          {
            path: "invoices",
            handle: invoicesHandle,
            lazy: async () => ({
              Component: (await import("../routes/InvoicesRoute"))
                .InvoicesRoute,
            }),
          },
          {
            path: "invoices/:invoiceId",
            handle: invoicesHandle,
            lazy: async () => ({
              Component: (await import("../routes/InvoiceDetailRoute"))
                .InvoiceDetailRoute,
            }),
          },
          {
            path: "payments",
            handle: paymentsHandle,
            lazy: async () => ({
              Component: (await import("../routes/PaymentsRoute"))
                .PaymentsRoute,
            }),
          },
          {
            path: "payments/:receiptId",
            handle: paymentsHandle,
            lazy: async () => ({
              Component: (await import("../routes/PaymentDetailRoute"))
                .PaymentDetailRoute,
            }),
          },
          {
            path: "payroll",
            handle: payrollHandle,
            lazy: async () => ({
              Component: (await import("../routes/PayrollRoute")).PayrollRoute,
            }),
          },
          {
            path: "revenue-cycle",
            handle: revenueCycleHandle,
            lazy: async () => ({
              Component: (await import("../routes/RevenueCycleRoute"))
                .RevenueCycleRoute,
            }),
          },
          {
            path: "accounts-payable",
            handle: accountsPayableHandle,
            lazy: async () => ({
              Component: (await import("../routes/AccountsPayableRoute"))
                .AccountsPayableRoute,
            }),
          },
          {
            path: "financial-reports",
            handle: financialReportsHandle,
            lazy: async () => ({
              Component: (await import("../routes/FinancialReportsRoute"))
                .FinancialReportsRoute,
            }),
          },
          {
            path: "accounting",
            handle: accountingHandle,
            lazy: async () => ({
              Component: (await import("../routes/AccountingRoute"))
                .AccountingRoute,
            }),
          },
          {
            path: "accounting/banking",
            handle: bankingHandle,
            lazy: async () => ({
              Component: (await import("../routes/BankingRoute")).BankingRoute,
            }),
          },
          {
            path: "accounting/quickbooks-migration",
            handle: qboMigrationHandle,
            lazy: async () => ({
              Component: (await import("../routes/QboMigrationRoute"))
                .QboMigrationRoute,
            }),
          },
          {
            path: "accounting/quickbooks-cutover",
            handle: qboCutoverHandle,
            lazy: async () => ({
              Component: (await import("../routes/QboCutoverRoute"))
                .QboCutoverRoute,
            }),
          },
          {
            path: "accounting/close",
            handle: accountingCloseHandle,
            lazy: async () => ({
              Component: (
                await import("../routes/AccountingCloseWorkspaceRoute")
              ).AccountingCloseWorkspaceRoute,
            }),
          },
          {
            path: "accounting/exceptions",
            handle: accountingHandle,
            lazy: async () => ({
              Component: (
                await import("../routes/AccountingExceptionsRoute")
              ).AccountingExceptionsRoute,
            }),
          },
          {
            path: "accounting/ar-reconciliation",
            handle: accountingHandle,
            lazy: async () => ({
              Component: (
                await import("../routes/AccountingArReconciliationRoute")
              ).AccountingArReconciliationRoute,
            }),
          },
          {
            path: "accounting/ap-reconciliation",
            handle: accountingHandle,
            lazy: async () => ({
              Component: (
                await import("../routes/AccountingApReconciliationRoute")
              ).AccountingApReconciliationRoute,
            }),
          },
          {
            path: "accounting/source-posting",
            handle: accountingHandle,
            lazy: async () => ({
              Component: (
                await import("../routes/AccountingSourcePostingRoute")
              ).AccountingSourcePostingRoute,
            }),
          },
          {
            path: "accounting/audit",
            handle: accountingHandle,
            lazy: async () => ({
              Component: (await import("../routes/AccountingAuditRoute"))
                .AccountingAuditRoute,
            }),
          },
          {
            path: "business-economics",
            handle: businessEconomicsHandle,
            lazy: async () => ({
              Component: (await import("../routes/BusinessEconomicsRoute"))
                .BusinessEconomicsRoute,
            }),
          },
          {
            path: "business-economics/administration",
            handle: economicsAdministrationHandle,
            lazy: async () => ({
              Component: (
                await import("../routes/EconomicsPolicyAdministrationRoute")
              ).EconomicsPolicyAdministrationRoute,
            }),
          },
          {
            path: "luminary",
            handle: luminaryHandle,
            lazy: async () => ({
              Component: (await import("../routes/LuminaryRoute"))
                .LuminaryRoute,
            }),
          },
          {
            path: "price-book",
            handle: priceBookHandle,
            lazy: async () => ({
              Component: (await import("../routes/PriceBookRoute"))
                .PriceBookRoute,
            }),
          },
          {
            path: "inventory",
            handle: inventoryHandle,
            lazy: async () => ({
              Component: (await import("../routes/InventoryRoute"))
                .InventoryRoute,
            }),
          },
          {
            path: "assets",
            handle: assetsHandle,
            lazy: async () => ({
              Component: (await import("../routes/AssetsRoute")).AssetsRoute,
            }),
          },
          {
            path: "purchasing",
            handle: purchasingHandle,
            lazy: async () => ({
              Component: (await import("../routes/PurchasingRoute"))
                .PurchasingRoute,
            }),
          },
          {
            path: "jobs",
            handle: jobsHandle,
            lazy: async () => ({
              Component: (await import("../routes/JobsRoute")).JobsRoute,
            }),
          },
          {
            path: "jobs/:jobId",
            handle: jobsHandle,
            lazy: async () => ({
              Component: (await import("../routes/JobDetailRoute"))
                .JobDetailRoute,
            }),
          },
          {
            path: "appointments/:appointmentId",
            handle: appointmentsHandle,
            lazy: async () => ({
              Component: (await import("../routes/AppointmentDetailRoute"))
                .AppointmentDetailRoute,
            }),
          },
          {
            path: "engineering",
            handle: engineeringHandle,
            lazy: async () => ({
              Component: (
                await import(
                  "../features/engineering-mobile/MobileEngineeringListPage"
                )
              ).MobileEngineeringListPage,
            }),
          },
          {
            path: "engineering/:commandId",
            handle: engineeringHandle,
            lazy: async () => ({
              Component: (
                await import(
                  "../features/engineering-mobile/MobileEngineeringDetailPage"
                )
              ).MobileEngineeringDetailPage,
            }),
          },
          {
            path: "owner-operations",
            handle: ownerOperationsHandle,
            lazy: async () => ({
              Component: (await import("../routes/OwnerOperationsRoute"))
                .OwnerOperationsRoute,
            }),
          },
          {
            path: "data-quality",
            handle: dataQualityHandle,
            lazy: async () => ({
              Component: (await import("../routes/DataQualityRoute"))
                .DataQualityRoute,
            }),
          },
          {
            path: "audit",
            handle: auditHandle,
            lazy: async () => ({
              Component: (await import("../routes/AuditRoute")).AuditRoute,
            }),
          },
          {
            path: "reports",
            handle: reportsHandle,
            lazy: async () => ({
              Component: (await import("../routes/ReportCenterRoute"))
                .ReportCenterRoute,
            }),
          },
          {
            path: "operator-guide",
            handle: operatorGuideHandle,
            lazy: async () => ({
              Component: (await import("../routes/OperatorGuideRoute"))
                .OperatorGuideRoute,
            }),
          },
          {
            path: "administration",
            handle: administrationHandle,
            lazy: async () => ({
              Component: (
                await import("../features/administration/AdministrationRoute")
              ).AdministrationRoute,
            }),
          },
          {
            path: "administration/factory-control",
            handle: factoryControlHandle,
            lazy: async () => ({
              Component: (await import("../routes/FactoryControlRoute"))
                .FactoryControlRoute,
            }),
          },
          {
            path: "admin/factory-control",
            handle: factoryControlHandle,
            lazy: async () => ({
              Component: (await import("../routes/FactoryControlRoute"))
                .FactoryControlRoute,
            }),
          },
          {
            path: "administration/identity-onboarding",
            handle: administrationHandle,
            lazy: async () => ({
              Component: (
                await import(
                  "../features/administration/IdentityOnboardingRoute"
                )
              ).IdentityOnboardingRoute,
            }),
          },
          {
            path: "administration/communications",
            handle: administrationHandle,
            lazy: async () => ({
              Component: (
                await import(
                  "../features/administration/CommunicationsAdministrationRoute"
                )
              ).CommunicationsAdministrationRoute,
            }),
          },
          {
            path: "*",
            handle: notFoundHandle,
            lazy: async () => {
              const module = await import("../routes/NotFoundRoute");
              return { Component: module.NotFoundRoute };
            },
          },
        ],
      },
    ],
  },
];

export const router = createBrowserRouter(appRoutes);
