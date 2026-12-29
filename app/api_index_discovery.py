"""Source identification, adapter dispatch, and safe paginated API discovery."""
from __future__ import annotations

from typing import Any

import httpx

from app.api_index_adapters import get_api_index_adapter
from app.api_index_profiles import (
    ApiIndexSpec,
    get_exclusion_reason,
    resolve_api_index_spec,
)


async def discover_via_api(
    client: httpx.AsyncClient,
    website_url: str,
    keyword: str,
    max_results: int = 10,
) -> dict[str, Any]:
    """Identify a supported public literature-index API and execute keyword discovery."""
    kw = (keyword or "").strip()
    if not kw:
        return {
            "source_id": None,
            "adapter_used": None,
            "status": "INVALID_KEYWORD",
            "records": [],
            "total_available": 0,
            "error": "Keyword must be non-empty.",
        }

    spec: ApiIndexSpec | None = resolve_api_index_spec(website_url)
    if spec is None:
        excl = get_exclusion_reason(website_url)
        return {
            "source_id": None,
            "adapter_used": None,
            "status": excl["status"] if excl else "UNSUPPORTED",
            "records": [],
            "total_available": 0,
            "error": excl["reason"] if excl else f"No verified public keyword-search API profile for: {website_url}",
        }

    if spec.requires_auth:
        return {
            "source_id": spec.source_id,
            "adapter_used": None,
            "status": "EXCLUDED",
            "records": [],
            "total_available": 0,
            "error": "Target requires authentication / API key and is excluded.",
        }

    adapter = get_api_index_adapter(spec.adapter_key)
    try:
        res = await adapter.search(client, spec, kw, max_results=max(1, int(max_results)))
        status_code = res.get("status_code", 200)
        partial_err = res.get("partial_error")
        recs = list(res.get("records") or [])
        if recs and (partial_err or (status_code and status_code != 200)):
            status = "PARTIAL"
        elif recs:
            status = "OK"
        else:
            status = f"HTTP_{status_code}" if status_code and status_code != 200 else "NO_RESULTS"
        return {
            "source_id": spec.source_id,
            "display_name": spec.display_name,
            "support_class": spec.support_class,
            "adapter_used": adapter.name,
            "status": status,
            "status_code": status_code,
            "records": recs,
            "total_available": int(res.get("total_available") or len(recs)),
            "error": partial_err or (f"HTTP {status_code}" if status in ("PARTIAL",) or status.startswith("HTTP_") else None),
        }
    except Exception as exc:
        return {
            "source_id": spec.source_id,
            "display_name": spec.display_name,
            "support_class": spec.support_class,
            "adapter_used": adapter.name,
            "status": "ERROR",
            "status_code": None,
            "records": [],
            "total_available": 0,
            "error": f"{type(exc).__name__}: {str(exc)[:220]}",
        }
