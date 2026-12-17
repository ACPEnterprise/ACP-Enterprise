"""Collect authenticated native-accounting readback with GET requests only.

The credential is accepted only as an owner-only file reference.  It is never
written to evidence or printed.  Without ``--collect`` this command performs a
local preflight and makes no network request.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path

from app.qbo_source.native_readback_collector import (
    NativeReadbackCollectionError,
    NativeReadbackCollector,
    ReadbackHttpResponse,
)
from app.qbo_source.post_admission_verification import canonical_digest


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        raise NativeReadbackCollectionError("runtime_redirect_rejected")


class UrllibReadbackTransport:
    def __init__(self, base_url: str, *, timeout_seconds: float = 10.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._opener = urllib.request.build_opener(_NoRedirect())

    def get(self, path: str, *, headers: Mapping[str, str]) -> ReadbackHttpResponse:
        request = urllib.request.Request(
            f"{self._base_url}/{path.lstrip('/')}",
            headers=dict(headers),
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                payload = response.read(16 * 1024 * 1024 + 1)
                if len(payload) > 16 * 1024 * 1024:
                    raise NativeReadbackCollectionError("runtime_response_too_large")
                value = json.loads(payload)
                return ReadbackHttpResponse(
                    status=response.status,
                    url=response.url,
                    headers={key.casefold(): value for key, value in response.headers.items()},
                    payload=value,
                )
        except urllib.error.HTTPError as error:
            if 300 <= error.code < 400:
                raise NativeReadbackCollectionError("runtime_redirect_rejected") from error
            return ReadbackHttpResponse(
                status=error.code,
                url=error.geturl(),
                headers={},
                payload={},
            )
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as error:
            raise NativeReadbackCollectionError("runtime_readback_unavailable") from error


def _owner_file(path: Path, *, expected_digest: str | None = None) -> bytes:
    path = path.expanduser().resolve()
    if path.is_symlink() or not path.is_file():
        raise NativeReadbackCollectionError("protected_input_unavailable")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise NativeReadbackCollectionError("protected_input_permissions_unsafe")
    payload = path.read_bytes()
    if expected_digest is not None and hashlib.sha256(payload).hexdigest() != expected_digest:
        raise NativeReadbackCollectionError("collection_request_digest_mismatch")
    return payload


def _write(path: Path, value: object) -> str:
    payload = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()
    if path.exists():
        if path.is_symlink() or path.read_bytes() != payload:
            raise NativeReadbackCollectionError("existing_capture_conflicts")
        return canonical_digest(value)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    return canonical_digest(value)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--expected-request-digest", required=True)
    parser.add_argument("--credential-file", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--collect", action="store_true")
    args = parser.parse_args()

    request_payload = _owner_file(
        args.request, expected_digest=args.expected_request_digest
    )
    request = json.loads(request_payload)
    if not isinstance(request, Mapping):
        raise NativeReadbackCollectionError("collection_request_invalid")
    credential_path = args.credential_file.expanduser().resolve()
    configured_reference = (
        request.get("authentication", {}).get("credential_reference")
        if isinstance(request.get("authentication"), Mapping)
        else None
    )
    if configured_reference != str(credential_path):
        raise NativeReadbackCollectionError("credential_reference_mismatch")
    credential = _owner_file(credential_path).decode().strip()
    if not credential:
        raise NativeReadbackCollectionError("credential_empty")
    if not args.collect:
        print(
            json.dumps(
                {
                    "state": "PREFLIGHT_READY",
                    "network_request_performed": False,
                    "credential_material_included": False,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        return
    if args.output is None:
        raise NativeReadbackCollectionError("output_required_for_collection")
    runtime = request.get("runtime")
    if not isinstance(runtime, Mapping):
        raise NativeReadbackCollectionError("runtime_invalid")
    collector = NativeReadbackCollector(
        UrllibReadbackTransport(str(runtime.get("base_url", "")))
    )
    capture = collector.collect(request, authorization_value=credential)
    digest = _write(args.output.expanduser().resolve(), capture)
    print(
        json.dumps(
            {
                "state": "AUTHENTICATED_NATIVE_READBACK_CAPTURED",
                "capture_digest": digest,
                "output": str(args.output.expanduser().resolve()),
                "http_methods": ["GET"],
                "credential_material_included": False,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


if __name__ == "__main__":
    main()
