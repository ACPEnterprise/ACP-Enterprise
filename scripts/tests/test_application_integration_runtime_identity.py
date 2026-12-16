import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "application_integration_acceptance",
    ROOT / "scripts" / "application-integration-acceptance.py",
)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_runtime_identity_requires_exact_nonproduction_candidate() -> None:
    sha = "a" * 40
    valid = {"status": "healthy", "version": sha, "environment": "preview"}
    assert MODULE.require_runtime_identity(valid) == valid

    invalid = (
        None,
        {**valid, "status": "degraded"},
        {**valid, "version": "application-integration-acceptance"},
        {**valid, "version": "A" * 40},
        {**valid, "environment": "production"},
        {**valid, "environment": "Production"},
        {**valid, "environment": "production "},
        {**valid, "environment": "   "},
        {**valid, "environment": ""},
    )
    for value in invalid:
        with pytest.raises(MODULE.AcceptanceFailure):
            MODULE.require_runtime_identity(value)
