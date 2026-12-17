"""Browser contracts for native CRM attachments and staged customer imports."""

from pathlib import Path

import httpx
import pytest
from app.platform.security.middleware import CORS_ALLOWED_HEADERS, CORS_ALLOWED_METHODS
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

ORIGIN = "https://crm.example.test"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "headers"),
    [
        ("/api/v1/customers/example/files", "x-file-name,x-content-sha256"),
        (
            "/api/v1/customer-import/batches",
            (
                "idempotency-key,x-customer-import-filename,x-customer-import-provider,"
                "x-customer-import-namespace,x-customer-import-mapping"
            ),
        ),
    ],
)
async def test_customer_upload_preflight(path, headers):
    app = FastAPI()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[ORIGIN],
        allow_credentials=True,
        allow_methods=CORS_ALLOWED_METHODS,
        allow_headers=CORS_ALLOWED_HEADERS,
    )
    request = {
        "Origin": ORIGIN,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": (
            "authorization,content-type,x-company-id,x-branch-id," + headers
        ),
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://api.example.test"
    ) as client:
        accepted = await client.options(path, headers=request)
        assert accepted.status_code == 200, accepted.text
        assert accepted.headers["access-control-allow-origin"] == ORIGIN
        assert accepted.headers["access-control-allow-credentials"] == "true"
        foreign = await client.options(
            path, headers={**request, "Origin": "https://other.example.test"}
        )
        assert foreign.status_code == 400
        assert "access-control-allow-origin" not in foreign.headers
        request["Access-Control-Request-Headers"] += ",x-unknown"
        assert (await client.options(path, headers=request)).status_code == 400


def test_verified_photo_blob_urls_are_permitted_only_as_images():
    root = Path(__file__).resolve().parents[3]
    config = (root / "frontend/nginx.preview.conf").read_text()
    policy = config.split('add_header Content-Security-Policy "', 1)[1].split('"', 1)[0]
    directives = {name: values for name, *values in map(str.split, policy.split(";"))}
    assert {key for key, values in directives.items() if "blob:" in values} == {"img-src"}
    assert directives["script-src"] == ["'self'"]
    assert directives["object-src"] == ["'none'"]
