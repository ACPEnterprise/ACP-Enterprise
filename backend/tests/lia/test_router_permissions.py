from __future__ import annotations

import inspect
from typing import get_args, get_type_hints

import pytest
from app.employee_operations.permissions import EmployeeOperationsPermission
from app.lia import router as lia_router
from app.lia.router import LiaReadContext


def _permission_code(endpoint) -> str:
    annotation = get_type_hints(endpoint, include_extras=True)["context"]
    dependency = get_args(annotation)[1].dependency
    return inspect.getclosurevars(dependency).nonlocals["permission_code"]


@pytest.mark.parametrize(
    "endpoint",
    (
        lia_router.readiness,
        lia_router.foundation_readiness_status,
        lia_router.retention_options,
        lia_router.briefing,
    ),
)
def test_diagnostic_endpoints_require_owner_lia_read(endpoint) -> None:
    assert _permission_code(endpoint) == EmployeeOperationsPermission.OWN_LIA_READ
    assert get_type_hints(endpoint, include_extras=True)["context"] == LiaReadContext
