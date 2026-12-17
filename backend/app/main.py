import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.access_agreements.router import router as access_agreements_router
from app.accounting.bank_provider_router import (
    router as accounting_bank_provider_router,
)
from app.accounting.banking_router import router as accounting_banking_router
from app.accounting.router import router as accounting_router
from app.accounts_payable.router import router as accounts_payable_router
from app.analytics.router import router as analytics_router
from app.api.health import router as health_router
from app.beacon.router import router as beacon_router
from app.business_economics.router import router as business_economics_router
from app.communications.router import router as communications_router
from app.core.config import settings
from app.customer_import.router import router as customer_import_router
from app.customer_migration.native_location_review import (
    router as location_identity_router,
)
from app.customer_migration.population_router import (
    router as customer_population_router,
)
from app.customers.router import router as customers_router
from app.data_quality.router import router as data_quality_router
from app.database.session import AsyncSessionFactory, engine
from app.database.tenant_context_middleware import DatabaseTenantContextMiddleware
from app.demo.router import router as demo_router
from app.dispatch.router import router as dispatch_router
from app.employee_operations.router import router as employee_operations_router
from app.engineering_capacity.router import router as engineering_capacity_router
from app.engineering_control.mobile.router import router as mobile_engineering_router
from app.engineering_control.repository_authorization.router import (
    router as repository_authorizations_router,
)
from app.engineering_control.repository_operation.router import (
    router as repository_operations_router,
)
from app.engineering_control.review.router import router as engineering_reviews_router
from app.engineering_control.router import router as engineering_commands_router
from app.engineering_control.scheduler.router import (
    router as engineering_scheduler_delegation_router,
)
from app.engineering_execution.controlled.router import (
    router as controlled_execution_router,
)
from app.engineering_execution.status.router import router as execution_status_router
from app.equipment_readiness.router import router as equipment_readiness_router
from app.estimates.router import router as estimates_router
from app.events.router import router as events_router
from app.events.schemas import BusinessEventCreate
from app.events.service import BusinessEventService
from app.events.types import EventType
from app.field_service.field_purchase_router import router as field_purchase_router
from app.field_service.router import router as field_service_router
from app.financial_reporting.router import router as financial_reporting_router
from app.inventory.router import router as inventory_router
from app.invoicing.router import router as invoicing_router
from app.jobs.router import router as jobs_router
from app.lia.router import router as lia_router
from app.luminary.router import router as luminary_router
from app.marketing.router import router as marketing_router
from app.migration_support.router import router as migration_support_router
from app.operational_assets.router import router as operational_assets_router
from app.operational_migration.product_router import router as migration_product_router
from app.operations.router import router as operations_router
from app.payments.router import router as payments_router
from app.payroll.commission_router import router as payroll_commission_router
from app.payroll.cutover_router import router as payroll_cutover_router
from app.payroll.historical_import_router import (
    router as payroll_historical_import_router,
)
from app.payroll.operator_router import router as payroll_operator_router
from app.payroll.router import router as payroll_router
from app.payroll.setup_router import router as payroll_setup_router
from app.pipeline.router import router as pipeline_router
from app.platform.audit.router import router as platform_audit_router
from app.platform.auth.router import router as auth_router
from app.platform.company.admin_router import router as company_admin_router
from app.platform.contracts.manifest import platform_contract_manifest
from app.platform.contracts.persistence import validate_persisted_permission_contract
from app.platform.contracts.router import (
    engineering_router as engineering_platform_contracts_router,
)
from app.platform.contracts.router import router as platform_contracts_router
from app.platform.factory_control.router import router as factory_control_router
from app.platform.launch_controls import validate_launch_role_matrix
from app.platform.onboarding.router import router as identity_onboarding_router
from app.platform.permissions.catalog import permission_catalog
from app.platform.permissions.router import router as authorization_router
from app.platform.reliability.correlation import CorrelationMiddleware
from app.platform.security.middleware import (
    CORS_ALLOWED_HEADERS,
    CORS_ALLOWED_METHODS,
    SecurityHeadersMiddleware,
    TrustedProxyMiddleware,
)
from app.platform.security.safe_output import install_sensitive_data_logging_controls
from app.platform.users.identity_router import (
    administration_router as identity_administration_router,
)
from app.platform.users.identity_router import (
    self_service_router as identity_self_service_router,
)
from app.price_book.router import router as price_book_router
from app.procurement_matching.router import router as procurement_matching_router
from app.purchasing.router import router as purchasing_router
from app.qbo_source.billpayment_check_router import (
    router as qbo_billpayment_check_router,
)
from app.qbo_source.card_tax_router import router as qbo_card_tax_router
from app.qbo_source.credit_refund_router import router as qbo_credit_refund_router
from app.qbo_source.deposit_transfer_router import (
    router as qbo_deposit_transfer_router,
)
from app.qbo_source.dimension_master_router import router as qbo_dimension_master_router
from app.qbo_source.purchase_journal_router import (
    router as qbo_purchase_journal_router,
)
from app.qbo_source.router import router as qbo_source_router
from app.qbo_source.runtime import (
    initialize_production_runtime_storage,
    initialize_sandbox_runtime_storage,
)
from app.qbo_source.sales_receipt_router import router as qbo_sales_receipt_router
from app.scheduling.router import router as scheduling_router
from app.service_agreements.router import router as service_agreements_router
from app.timekeeping.router import router as timekeeping_router
from app.worker_control.recovery_acknowledgement import (
    router as worker_recovery_router,
)
from app.worker_control.recovery_acknowledgement import (
    worker_router as worker_recovery_transport_router,
)
from app.worker_control.transport.http.router import router as worker_transport_router
from app.workforce.router import router as workforce_router

logging.basicConfig(
    level=getattr(logging, settings.log_level),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
install_sensitive_data_logging_controls()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    initialize_sandbox_runtime_storage(settings)
    initialize_production_runtime_storage(settings)
    permission_catalog.validate()
    validate_launch_role_matrix(permission_catalog)
    platform_contract_manifest.assert_expected(
        settings.platform_contract_expected_fingerprint
    )
    async with AsyncSessionFactory() as session:
        if settings.environment in {"preview", "production"}:
            reconciliation = await validate_persisted_permission_contract(session)
            if reconciliation.unknown_company_codes:
                logging.getLogger(__name__).warning(
                    "Unknown persisted Company permissions require reconciliation: %s",
                    ", ".join(reconciliation.unknown_company_codes),
                )
        await BusinessEventService.publish(
            session=session,
            event_data=BusinessEventCreate(
                event_type=EventType.SYSTEM_STARTED,
                entity_type="system",
                payload={
                    "application": settings.app_name,
                    "version": settings.app_version,
                    "environment": settings.environment,
                },
            ),
        )

    yield

    await engine.dispose()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=("Real-time business operating system for home-service companies."),
    lifespan=lifespan,
    docs_url="/docs" if settings.api_documentation_enabled else None,
    redoc_url="/redoc" if settings.api_documentation_enabled else None,
    openapi_url="/openapi.json" if settings.api_documentation_enabled else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allowed_origins,
    allow_credentials=True,
    allow_methods=CORS_ALLOWED_METHODS,
    allow_headers=CORS_ALLOWED_HEADERS,
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
app.add_middleware(TrustedProxyMiddleware, configuration=settings)
app.add_middleware(SecurityHeadersMiddleware, configuration=settings)
app.add_middleware(DatabaseTenantContextMiddleware)
app.add_middleware(CorrelationMiddleware)

app.include_router(health_router)
app.include_router(access_agreements_router)
app.include_router(events_router)
app.include_router(analytics_router)
app.include_router(accounting_router)
app.include_router(accounting_banking_router)
app.include_router(accounting_bank_provider_router)
app.include_router(financial_reporting_router)
app.include_router(beacon_router)
app.include_router(business_economics_router)
app.include_router(luminary_router)
app.include_router(customers_router)
app.include_router(customer_import_router)
app.include_router(pipeline_router)
app.include_router(marketing_router)
app.include_router(data_quality_router)
app.include_router(demo_router)
app.include_router(location_identity_router)
app.include_router(customer_population_router)
app.include_router(auth_router)
app.include_router(authorization_router)
app.include_router(platform_audit_router)
app.include_router(platform_contracts_router)
app.include_router(factory_control_router)
app.include_router(engineering_platform_contracts_router)
app.include_router(company_admin_router)
app.include_router(identity_self_service_router)
app.include_router(identity_administration_router)
app.include_router(identity_onboarding_router)
app.include_router(scheduling_router)
app.include_router(service_agreements_router)
app.include_router(timekeeping_router)
app.include_router(jobs_router)
app.include_router(lia_router)
app.include_router(inventory_router)
app.include_router(operational_assets_router)
app.include_router(equipment_readiness_router)
app.include_router(purchasing_router)
app.include_router(procurement_matching_router)
app.include_router(operations_router)
app.include_router(dispatch_router)
app.include_router(employee_operations_router)
app.include_router(workforce_router)
app.include_router(field_service_router)
app.include_router(field_purchase_router)
app.include_router(price_book_router)
app.include_router(estimates_router)
app.include_router(invoicing_router)
app.include_router(payments_router)
app.include_router(payroll_router)
app.include_router(payroll_setup_router)
app.include_router(payroll_operator_router)
app.include_router(payroll_cutover_router)
app.include_router(payroll_commission_router)
app.include_router(payroll_historical_import_router)
app.include_router(accounts_payable_router)
app.include_router(communications_router)
app.include_router(engineering_commands_router)
app.include_router(engineering_scheduler_delegation_router)
app.include_router(engineering_reviews_router)
app.include_router(repository_authorizations_router)
app.include_router(repository_operations_router)
app.include_router(mobile_engineering_router)
app.include_router(engineering_capacity_router)
app.include_router(execution_status_router)
app.include_router(controlled_execution_router)
app.include_router(worker_transport_router)
app.include_router(worker_recovery_router)
app.include_router(worker_recovery_transport_router)
app.include_router(qbo_source_router)
app.include_router(qbo_card_tax_router)
app.include_router(qbo_billpayment_check_router)
app.include_router(qbo_credit_refund_router)
app.include_router(qbo_deposit_transfer_router)
app.include_router(qbo_dimension_master_router)
app.include_router(qbo_purchase_journal_router)
app.include_router(qbo_sales_receipt_router)
app.include_router(migration_product_router)
app.include_router(migration_support_router)


@app.get("/", tags=["System"])
async def root() -> dict[str, str]:
    return {
        "application": settings.app_name,
        "version": settings.app_version,
        "message": "ACP Enterprise is online.",
    }
