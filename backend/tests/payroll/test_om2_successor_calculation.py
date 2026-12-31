"""Synthetic PostgreSQL/ASGI qualification only. No production router is edited."""
import base64
import importlib.util
import inspect
import json
import os
import sys
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4, UUID
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from app.payroll.operations import PayrollOperationsService
from app.platform.branch.models import Branch
from app.timekeeping.commands import RecordManualTime
from app.timekeeping.service import WorkdayTimeService
from app.timekeeping.permissions import TimekeepingPermission as TP
import httpx
import pytest
from sqlalchemy import select
from app.core.config import settings
from app.payroll import operator_router as op
from app.payroll.contracts import SalariedTimeRequirement
from app.payroll.tax_authority import PayrollInputDomain, AuthorityRequirement
from tests.payroll import test_native_calculate_http as fixtures
from tests.payroll.test_native_calculate_http import native_calculate_database

pytestmark = pytest.mark.asyncio
ROOT = Path(__file__).parent
OFFICE = "office.weekly.v1"
COMPANY = "company.friday.0000.v1"
EXTRA = {"social_security_employer":"employer_contribution",
         "medicare_employer":"employer_contribution", "after_tax_plan":"deduction"}

def fixture(case):
    # Vary the upstream synthetic seed before its authority digests are computed.
    source = inspect.getsource(fixtures._seed_case)
    def edit(old, new, count=1):
        nonlocal source
        assert source.count(old) == count, old
        source = source.replace(old, new)
    edit("all-county.weekly-saturday-friday.v1", OFFICE, 2)
    edit("policy_value = fixture_policy(company_id)", """policy_value = fixture_policy(company_id)
        policy_value = replace(policy_value, definition=replace(policy_value.definition,
            schedule_definition_id=schedule, salaried_time_requirement=requirement))""")
    if '            "social_security_employer",' in source:
        edit(
            '            "medicare_employer",',
            '            "medicare_employer",\n            "after_tax_plan",',
        )
        edit(
            '                authority_domain=(\n                    "employer_contribution"\n                    if key.endswith("_employer")\n                    else "tax"\n                ),',
            '                authority_domain=extra.get(key, "tax"),',
        )
    else:
        edit('            "medicare_employee",', '            "medicare_employee", *extra,')
        edit('authority_domain="tax",', 'authority_domain=extra.get(key, "tax"),')
    edit('priority=None,','priority=1 if key=="after_tax_plan" else None,')
    edit('public_parameters={},','public_parameters={"basis":"fixed_amount","fixed_amount":"25.00"} if key=="after_tax_plan" else {},')
    edit('nonce = b"0123456789ab"', 'nonce = os.urandom(12)')
    edit('cipher_key = b"n" * 32','cipher_key = synthetic_key')
    if case == "missing_fit":
        edit('            "federal_income_tax",','')
    if case in ("hourly","hourly_mismatch","hourly_native"):
        edit('kind=CompensationType.SALARIED,','kind=CompensationType.HOURLY,')
        edit('rate=Decimal("1000.00"),','rate=Decimal("24.00"),')
        edit('compensation_type="salaried",','compensation_type="hourly",')
        edit('hourly_rate=None,','hourly_rate=compensation_value.hourly_rate,')
        edit('salary_amount=Decimal("1000.00"),','salary_amount=None,')
        edit('salary_frequency="weekly",','salary_frequency=None,')
    source = source.split("        run_digest = canonical_digest(")[0] + "    return company_id, employee_id, period_id"
    key = os.urandom(32)
    env = dict(vars(fixtures), os=os, synthetic_key=key, extra=EXTRA,
               schedule=COMPANY if case in ("mismatch","hourly_mismatch") else OFFICE,
               requirement=SalariedTimeRequirement.POLICY_DEPENDENT if case=="time" else SalariedTimeRequirement.NOT_REQUIRED)
    exec(compile(source, "<synthetic native fixture>", "exec"), env)
    return env["_seed_case"], key

def preserved(monkeypatch):
    spec = importlib.util.spec_from_file_location("app.payroll.preserved_builder", ROOT/"om2_preserved_builder.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(op, "build_federal_authority_inputs", module.build_federal_authority_inputs)

@pytest.mark.parametrize("case", (["native","hourly_native","missing_fit"] if os.getenv("CHECK_SUCCESSOR")=="1" else ["mismatch","hourly_mismatch","time","native","hourly_native","reference","missing_fit","hourly"]))
async def test_case(case, native_calculate_database, monkeypatch):
    assert os.environ["ENVIRONMENT"] == "test"
    # The recovery package's runner uses a private Unix socket.  The integrated
    # qualification harness may use an equally disposable isolated PostgreSQL
    # service, so bind only to the harness-owned database identity.
    assert settings.database_url.startswith("postgresql+asyncpg://")
    factory = native_calculate_database
    seed, key = fixture(case)
    company, employee_id, period_id = await seed(factory)
    monkeypatch.setattr(settings, "payroll_input_active_kid", "native-test")
    monkeypatch.setattr(settings,"payroll_input_encryption_keys",{"native-test":base64.b64encode(key).decode()})
    context = await fixtures._context_for(factory, company)
    async with factory() as session:
        branch = await session.get(Branch, context.membership.default_branch_id)
        codes = {fixtures.PayrollPermission.RUN_ASSEMBLE,fixtures.PayrollPermission.REPORTING_READ,
                 TP.MANUAL_ENTRY,TP.APPROVE,TP.ADMIN_READ,TP.PAY_PERIOD_MANAGE}
        added = tuple(fixtures.Permission(id=uuid4(),code=code,name=code,resource="payroll",action="test",status="active")
                      for code in codes if not context.has_permission(code))
        context = replace(context,authorized_branches=(branch,),active_branch=branch,
                          effective_permissions=context.effective_permissions+added)
        if case in ("hourly","hourly_mismatch","hourly_native","time"):
            period = await session.get(fixtures.PayPeriod,period_id)
            service = WorkdayTimeService()
            for day in range(5):
                start = datetime(2026,9,7+day,12,tzinfo=timezone.utc)
                rev = await service.record_manual_time(session,context=context,command=RecordManualTime(
                    employee_id=employee_id,branch_id=branch.id,work_date=start.date(),timezone="America/New_York",
                    start_at=start,end_at=start+timedelta(hours=9),approved_duration_minutes=None,reason="Synthetic calculation qualification"))
                sub = await service.submit(session,context=context,revision_id=rev.id)
                await service.approve(session,context=context,revision_id=sub.id)
            snap = await service.seal_payroll_input(session,context=context,employee_id=employee_id,pay_period=period)
            assert snap.total_approved_minutes==2700
    app = fixtures._app_for(factory, context)
    trace = {"case":case,"period":OFFICE,"policy":COMPANY if case in ("mismatch","hourly_mismatch") else OFFICE}
    trace["sealed_minutes"] = snap.total_approved_minutes if case in ("time","hourly","hourly_mismatch","hourly_native") else None
    original = op.PayrollAuthorityService.evaluate_admission
    async def observe(self, *args, **kwargs):
        result = await original(self,*args,**kwargs)
        trace["time_supplied"] = kwargs["time_input"] is not None
        trace.update(admission=result.state.value, blockers=list(result.blockers))
        return result
    monkeypatch.setattr(op.PayrollAuthorityService,"evaluate_admission",observe)
    reference = not os.getenv("CHECK_SUCCESSOR") and case in ("reference","missing_fit","hourly")
    if reference:
        preserved(monkeypatch)
    evaluate = op.PayrollInputAuthorityService.evaluate_admission
    async def inputs(self,*args,**kwargs):
        reqs = kwargs["requirements"]
        if reference:
            # Only add required authorities. Never replace a resolution or calculation.
            reqs += tuple(AuthorityRequirement(PayrollInputDomain(domain),name,reqs[0].employee_id)
                          for name,domain in EXTRA.items())
            kwargs["requirements"] = reqs
        trace["requirements"] = [r.authority_key for r in reqs]
        result = await evaluate(self,*args,**kwargs)
        trace["tax_admission"] = result.state.value
        return result
    monkeypatch.setattr(op.PayrollInputAuthorityService,"evaluate_admission",inputs)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
        assembled = await client.post("/api/v1/payroll/operator/runs/assemble",json={
            "pay_period_id":str(period_id),"employee_ids":[str(employee_id)],"currency":"USD",
            "members":[{"employee_id":str(employee_id),"disposition":"pending_calculation"}]})
        assert assembled.status_code==200,assembled.text
        trace["assembly"]=assembled.status_code
        run_id = UUID(assembled.json()["run_id"])
    url = f"/api/v1/payroll/operator/runs/{run_id}/calculate"
    payload = {"idempotency_key":str(uuid4())}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
        if case in ("mismatch","hourly_mismatch","time"):
            with pytest.raises(fixtures.GrossPayCalculationError, match="Payroll calculation admission is not ready") as err:
                await client.post(url,json=payload)
            trace["error"] = str(err.value)
            assert trace["blockers"] == ["pay_period_schedule_policy_mismatch" if case in ("mismatch","hourly_mismatch") else "sealed_approved_time_input_missing"]
            assert "tax_admission" not in trace
            assert trace["time_supplied"] == (case=="hourly_mismatch")
        else:
            response = await client.post(url,json=payload)
            trace["status"] = response.status_code
            if case=="missing_fit":
                assert response.status_code==409 and trace["tax_admission"]=="missing"
            else:
                assert response.status_code==200, response.text
                replay = await client.post(url,json=payload)
                assert replay.status_code==200 and replay.json()["replayed"]
                fresh_key_replay = await client.post(
                    url, json={"idempotency_key": str(uuid4())}
                )
                assert fresh_key_replay.status_code == 200
                assert fresh_key_replay.json()["replayed"]
                trace["replay"] = True
    async with factory() as session:
        async def rows(model):
            return (await session.scalars(select(model).where(model.company_id==company))).all()
        gross = await rows(fixtures.PayrollGrossCalculationResultRecord)
        taxes = await rows(fixtures.PayrollTaxDeductionResultRecord)
        receipts = [x for x in await rows(fixtures.MutationReceipt) if x.operation=="payroll.run.calculate"]
        snapshots = await rows(fixtures.PayrollCalculationInputSnapshotRecord)
        trace["rows"] = list(map(len,(gross,taxes,receipts,snapshots)))
        operations = PayrollOperationsService()
        summary = await operations.period(session,context=context,pay_period_id=period_id)
        trace["exceptions"]=list(summary.employees[0].exception_codes)
        if case in ("mismatch","hourly_mismatch","time","missing_fit"):
            assert "WITHHOLDING_NOT_CALCULATED" in trace["exceptions"]
            assert trace["rows"] == [0]*4
        else:
            assert trace["rows"] == [1]*4
            tax, = taxes
            run = await session.get(fixtures.PayrollRunRecord,run_id)
            member, = await rows(fixtures.PayrollRunMemberRecord)
            assert member.gross_result_id == gross[0].id == tax.gross_result_id
            assert member.tax_result_id == tax.id and gross[0].lifecycle=="approved"
            trace["components"] = {item["component_key"]:item["amount"] for item in tax.components}
            trace["totals"] = [str(v) for v in (tax.gross_pay,tax.employee_tax_total,tax.employee_deduction_total,tax.net_pay_candidate,tax.employer_contribution_total)]
            assert "WITHHOLDING_NOT_CALCULATED" not in trace["exceptions"]
            register, = await operations.registers(session,context=context)
            row, = register["members"]
            assert [row[k] for k in ("gross","employee_taxes","deductions","net_pay","employer_liabilities")]==trace["totals"]
            trace["register_bound"]=True
            # Independent arithmetic from the retained synthetic audit, valid only for these fixtures.
            hourly = case in ("hourly","hourly_native")
            full = reference or bool(os.getenv("CHECK_SUCCESSOR"))
            gross_amount = D(45*24+5*12 if hourly else 1000)
            adjusted = gross_amount*52-8600
            assert 19900 <= adjusted < 57900
            cents = lambda n: n.quantize(D(".01"))
            fit = cents((1240+(adjusted-19900)*D(".12"))/52)
            ss, med = cents(gross_amount*D(".062")), cents(gross_amount*D(".0145"))
            expected = {"social_security_employee":ss,"medicare_employee":med,"federal_income_tax_withholding":fit}
            deduction = D("25.00") if full else D(0)
            if full:
                expected.update(social_security_employer=ss,medicare_employer=med,after_tax_plan=deduction)
            assert len(tax.components)==len(expected)
            assert {k:D(v) for k,v in trace["components"].items()} == expected
            assert list(map(D,trace["totals"])) == [gross_amount,fit+ss+med,deduction,gross_amount-fit-ss-med-deduction,ss+med if full else D(0)]
            trace["complete"] = full
            assert [run.aggregate_gross,run.aggregate_employee_taxes,run.aggregate_employee_deductions,run.aggregate_net_pay,run.aggregate_employer_contributions] == list(map(D,trace["totals"]))
            assert tax.net_pay_candidate == tax.gross_pay-tax.employee_tax_total-tax.employee_deduction_total
    print("P0TRACE",json.dumps(trace,sort_keys=True))

