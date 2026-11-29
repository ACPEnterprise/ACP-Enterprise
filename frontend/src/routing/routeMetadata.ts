import type { ShellRouteHandle } from "../layout";

export const commandCenterHandle = {
  workspace: {
    pageTitle: "Command Center",
    breadcrumbs: [{ label: "Command Center" }],
    helpTopic: "command-center",
    aiContext: "command-center",
  },
} as const satisfies ShellRouteHandle;

export const onboardingHandle = {
  workspace: {
    pageTitle: "Set up your company",
    breadcrumbs: [{ label: "Set up your company" }],
    helpTopic: "commercial-onboarding",
    aiContext: "migration",
  },
} as const satisfies ShellRouteHandle;

export const liaHandle = {
  workspace: {
    pageTitle: "LIA",
    breadcrumbs: [{ label: "LIA" }],
    helpTopic: "lia",
    aiContext: "lia",
  },
} as const satisfies ShellRouteHandle;

export const accountSecurityHandle = {
  workspace: {
    pageTitle: "Account & Security",
    breadcrumbs: [{ label: "Account & Security" }],
    helpTopic: "account-security",
    aiContext: "account-security",
  },
} as const satisfies ShellRouteHandle;

export const economicsAdministrationHandle = {
  workspace: {
    pageTitle: "Economics Administration",
    breadcrumbs: [
      { label: "Business Economics", path: "/business-economics" },
      { label: "Administration" },
    ],
    helpTopic: "business-economics",
    aiContext: "business-economics-administration",
  },
} as const satisfies ShellRouteHandle;

export const missionControlHandle = {
  workspace: {
    pageTitle: "Mission Control",
    breadcrumbs: [{ label: "Mission Control" }],
    helpTopic: "mission-control",
    aiContext: "mission-control",
  },
} as const satisfies ShellRouteHandle;

export const missionControlMetricHandle = {
  workspace: {
    pageTitle: "Mission Control detail",
    breadcrumbs: [
      { label: "Mission Control", path: "/mission-control" },
      { label: "Metric detail" },
    ],
    helpTopic: "mission-control",
    aiContext: "mission-control",
  },
} as const satisfies ShellRouteHandle;

export const customersHandle = {
  workspace: {
    pageTitle: "Customers",
    breadcrumbs: [{ label: "Customers" }],
    helpTopic: "customer-management",
    aiContext: "customers",
  },
} as const satisfies ShellRouteHandle;

export const pipelineHandle = {
  workspace: {
    pageTitle: "Pipeline",
    breadcrumbs: [{ label: "Pipeline" }],
    helpTopic: "pipeline",
    aiContext: "pipeline",
  },
} as const satisfies ShellRouteHandle;

export const marketingProviderConnectionsHandle = {
  workspace: {
    pageTitle: "Google Ads Connection",
    breadcrumbs: [
      { label: "Marketing" },
      { label: "Provider Connections" },
      { label: "Google Ads" },
    ],
    helpTopic: "marketing-provider-connections",
    aiContext: "marketing-google-ads-connection",
  },
} as const satisfies ShellRouteHandle;

export const serviceAgreementsHandle = {
  workspace: {
    pageTitle: "Service Agreements",
    breadcrumbs: [{ label: "Service Agreements" }],
    helpTopic: "service-agreements",
    aiContext: "service-agreements",
  },
} as const satisfies ShellRouteHandle;

export const customerDetailHandle = {
  workspace: {
    pageTitle: "Customer",
    breadcrumbs: [
      { label: "Customers", path: "/customers" },
      { label: "Customer" },
    ],
    helpTopic: "customer-management",
    aiContext: "customers",
  },
} as const satisfies ShellRouteHandle;

export const jobsHandle = {
  workspace: {
    pageTitle: "Jobs",
    breadcrumbs: [{ label: "Jobs" }],
    helpTopic: "jobs",
    aiContext: "jobs",
  },
} as const satisfies ShellRouteHandle;

export const appointmentsHandle = {
  workspace: {
    pageTitle: "Appointment",
    breadcrumbs: [
      { label: "Scheduling", path: "/scheduling" },
      { label: "Appointment" },
    ],
    helpTopic: "scheduling",
    aiContext: "scheduling",
  },
} as const satisfies ShellRouteHandle;

export const schedulingHandle = {
  workspace: {
    pageTitle: "Scheduling",
    breadcrumbs: [{ label: "Scheduling" }],
    helpTopic: "scheduling",
    aiContext: "scheduling",
  },
} as const satisfies ShellRouteHandle;

export const dispatchHandle = {
  workspace: {
    pageTitle: "Dispatch",
    breadcrumbs: [{ label: "Dispatch" }],
    helpTopic: "dispatch",
    aiContext: "dispatch",
  },
} as const satisfies ShellRouteHandle;

export const technicianHandle = {
  workspace: {
    pageTitle: "My day",
    breadcrumbs: [{ label: "My day" }],
    helpTopic: "technician-itinerary",
    aiContext: "technician-itinerary",
  },
} as const satisfies ShellRouteHandle;

export const workdayHandle = {
  workspace: {
    pageTitle: "My time clock",
    breadcrumbs: [{ label: "My time clock" }],
    helpTopic: "workday-time",
    aiContext: "workday-time",
  },
} as const satisfies ShellRouteHandle;

export const workforceHandle = {
  workspace: {
    pageTitle: "Workforce",
    breadcrumbs: [{ label: "Workforce" }],
    helpTopic: "workforce-operations",
    aiContext: "workforce-operations",
  },
} as const satisfies ShellRouteHandle;

export const inventoryHandle = {
  workspace: {
    pageTitle: "Inventory",
    breadcrumbs: [{ label: "Inventory" }],
    helpTopic: "inventory",
    aiContext: "inventory",
  },
} as const satisfies ShellRouteHandle;

export const assetsHandle = {
  workspace: {
    pageTitle: "Assets & Fleet",
    breadcrumbs: [{ label: "Assets & Fleet" }],
    helpTopic: "operational-assets",
    aiContext: "operational-assets",
  },
} as const satisfies ShellRouteHandle;

export const purchasingHandle = {
  workspace: {
    pageTitle: "Purchasing",
    breadcrumbs: [{ label: "Purchasing" }],
    helpTopic: "purchasing",
    aiContext: "purchasing",
  },
} as const satisfies ShellRouteHandle;

export const priceBookHandle = {
  workspace: {
    pageTitle: "Price Book",
    breadcrumbs: [{ label: "Price Book" }],
    helpTopic: "price-book",
    aiContext: "price-book",
  },
} as const satisfies ShellRouteHandle;

export const pricingIntelligenceHandle = {
  workspace: {
    pageTitle: "Owner-Directed Pricing",
    breadcrumbs: [
      { label: "Price Book", path: "/price-book" },
      { label: "Owner-Directed Pricing" },
    ],
    helpTopic: "pricing-intelligence",
    aiContext: "pricing-intelligence",
  },
} as const satisfies ShellRouteHandle;

export const estimatesHandle = {
  workspace: {
    pageTitle: "Estimates",
    breadcrumbs: [{ label: "Estimates" }],
    helpTopic: "estimates",
    aiContext: "estimates",
  },
} as const satisfies ShellRouteHandle;

export const invoicesHandle = {
  workspace: {
    pageTitle: "Invoices",
    breadcrumbs: [{ label: "Invoices" }],
    helpTopic: "invoices",
    aiContext: "invoices",
  },
} as const satisfies ShellRouteHandle;

export const paymentsHandle = {
  workspace: {
    pageTitle: "Payments",
    breadcrumbs: [{ label: "Payments" }],
    helpTopic: "payments",
    aiContext: "payments",
  },
} as const satisfies ShellRouteHandle;

export const revenueCycleHandle = {
  workspace: {
    pageTitle: "Revenue cycle",
    breadcrumbs: [{ label: "Revenue cycle" }],
    helpTopic: "revenue-cycle",
    aiContext: "revenue-cycle",
  },
} as const satisfies ShellRouteHandle;

export const accountsPayableHandle = {
  workspace: {
    pageTitle: "Accounts Payable",
    breadcrumbs: [{ label: "Accounts Payable" }],
    helpTopic: "accounts-payable",
    aiContext: "accounts-payable",
  },
} as const satisfies ShellRouteHandle;

export const financialReportsHandle = {
  workspace: {
    pageTitle: "Financial Reports",
    breadcrumbs: [{ label: "Financial Reports" }],
    helpTopic: "financial-reporting",
    aiContext: "financial-reporting",
  },
} as const satisfies ShellRouteHandle;

export const accountingHandle = {
  workspace: {
    pageTitle: "Accounting",
    breadcrumbs: [{ label: "Accounting" }],
    helpTopic: "accounting-operations",
    aiContext: "accounting-operations",
  },
} as const satisfies ShellRouteHandle;

export const bankingHandle = {
  workspace: {
    pageTitle: "Banking",
    breadcrumbs: [
      { label: "Accounting", path: "/financial-reports" },
      { label: "Banking" },
    ],
    helpTopic: "banking",
    aiContext: "accounting-banking",
  },
} as const satisfies ShellRouteHandle;

export const qboMigrationHandle = {
  workspace: {
    pageTitle: "QuickBooks Migration",
    breadcrumbs: [
      { label: "Accounting", path: "/financial-reports" },
      { label: "QuickBooks Migration" },
    ],
    helpTopic: "quickbooks-migration",
    aiContext: "qbo-native-application",
  },
} as const satisfies ShellRouteHandle;

export const qboCutoverHandle = {
  workspace: {
    pageTitle: "QuickBooks Cutover",
    breadcrumbs: [
      { label: "Accounting", path: "/financial-reports" },
      { label: "QuickBooks Cutover" },
    ],
    helpTopic: "quickbooks-cutover",
    aiContext: "qbo-opening-state-review",
  },
} as const satisfies ShellRouteHandle;

export const accountingCloseHandle = {
  workspace: {
    pageTitle: "Accountant Close",
    breadcrumbs: [
      { label: "Accounting", path: "/financial-reports" },
      { label: "Accountant Close" },
    ],
    helpTopic: "accountant-close",
    aiContext: "accounting-close-review",
  },
} as const satisfies ShellRouteHandle;

export const businessEconomicsHandle = {
  workspace: {
    pageTitle: "Business Economics",
    breadcrumbs: [{ label: "Business Economics" }],
    helpTopic: "business-economics",
    aiContext: "business-economics",
  },
} as const satisfies ShellRouteHandle;

export const luminaryHandle = {
  workspace: {
    pageTitle: "Luminary",
    breadcrumbs: [{ label: "Luminary" }],
    helpTopic: "luminary",
    aiContext: "luminary",
  },
} as const satisfies ShellRouteHandle;

export const payrollHandle = {
  workspace: {
    pageTitle: "Payroll Administration",
    breadcrumbs: [{ label: "Payroll" }],
    helpTopic: "payroll-administration",
    aiContext: "payroll-administration",
  },
} as const satisfies ShellRouteHandle;

export const engineeringHandle = {
  workspace: {
    pageTitle: "Engineering",
    breadcrumbs: [{ label: "Engineering", path: "/engineering" }],
    helpTopic: "engineering-control",
    aiContext: "engineering-control",
  },
} as const satisfies ShellRouteHandle;

export const administrationHandle = {
  workspace: {
    pageTitle: "Administration",
    breadcrumbs: [{ label: "Administration" }],
    helpTopic: "role-administration",
    aiContext: "role-administration",
  },
} as const satisfies ShellRouteHandle;

export const factoryControlHandle = {
  workspace: {
    pageTitle: "Factory Control",
    breadcrumbs: [
      { label: "Administration", path: "/administration" },
      { label: "Factory Control" },
    ],
    helpTopic: "factory-control",
    aiContext: "factory-control-telemetry",
  },
} as const satisfies ShellRouteHandle;

export const auditHandle = {
  workspace: {
    pageTitle: "Audit history",
    breadcrumbs: [{ label: "Audit history" }],
    helpTopic: "audit-history",
  },
} as const satisfies ShellRouteHandle;

export const dataQualityHandle = {
  workspace: {
    pageTitle: "Data Quality",
    breadcrumbs: [{ label: "Data Quality" }],
    helpTopic: "data-quality",
    aiContext: "operational-data-quality",
  },
} as const satisfies ShellRouteHandle;

export const reportsHandle = {
  workspace: {
    pageTitle: "Report Center",
    breadcrumbs: [{ label: "Report Center" }],
    helpTopic: "report-center",
  },
} as const satisfies ShellRouteHandle;

export const operatorGuideHandle = {
  workspace: {
    pageTitle: "Operator guide",
    breadcrumbs: [{ label: "Operator guide" }],
    helpTopic: "operator-guide",
  },
} as const satisfies ShellRouteHandle;

export const salesDemoHandle = {
  workspace: {
    pageTitle: "Sales training",
    breadcrumbs: [{ label: "Sales training" }],
    helpTopic: "sales-demo",
    aiContext: "sales-demo",
  },
} as const satisfies ShellRouteHandle;

export const ownerOperationsHandle = {
  workspace: {
    pageTitle: "Owner Operations",
    breadcrumbs: [{ label: "Owner Operations" }],
    helpTopic: "owner-operations",
  },
} as const satisfies ShellRouteHandle;

export const notFoundHandle = {
  workspace: {
    pageTitle: "Page not found",
    breadcrumbs: [{ label: "Page not found" }],
  },
} as const satisfies ShellRouteHandle;
