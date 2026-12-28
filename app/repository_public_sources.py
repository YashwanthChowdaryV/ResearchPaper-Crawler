"""Public official API clients for medical repositories and preprint servers.

All clients respect rate limits, timeouts, and Retry-After headers. Zero access-control
or anti-bot bypassing.
"""
from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.ojs import _retry_after_seconds

DEFAULT_REPO_HEADERS = {
    "User-Agent": "ResearchReachBot/1.0 (Academic research crawler; mailto:researchreach@example.org)",
    "Accept": "application/json, application/xml, text/plain;q=0.9, */*;q=0.8",
}

NCBI_EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
EUROPE_PMC_BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest"
BIORXIV_API_BASE = "https://api.biorxiv.org/details"
CROSSREF_BASE = "https://api.crossref.org/works"
ZENODO_BASE = "https://zenodo.org/api/records"
FIGSHARE_BASE = "https://api.figshare.com/v2"
OSF_BASE = "https://api.osf.io/v2"
SCIELO_ARTICLEMETA_BASE = "https://articlemeta.scielo.org/api/v1"


async def _request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    delay: float = 0.4,
    retries: int = 2,
    **kwargs: Any,
) -> httpx.Response:
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            if delay > 0:
                await asyncio.sleep(delay)
            resp = await client.request(method, url, **kwargs)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                wait_s = _retry_after_seconds(resp, float(2 ** attempt)) if resp.status_code in (429, 503) else float(2 ** attempt)
                await asyncio.sleep(min(wait_s, 10.0))
                continue
            return resp
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            last_exc = exc
            if attempt >= retries:
                raise
            await asyncio.sleep(min(float(2 ** attempt), 6.0))
    raise RuntimeError(f"Failed request after retries: {url} ({last_exc})")


async def ncbi_pmc_esearch(
    client: httpx.AsyncClient,
    query: str,
    retmax: int = 10,
    retstart: int = 0,
    delay: float = 0.4,
) -> dict[str, Any]:
    """Query NCBI E-utilities ``esearch.fcgi`` for open-access PMC numeric IDs."""
    r = await _request_with_retry(
        client,
        "GET",
        f"{NCBI_EUTILS_BASE}/esearch.fcgi",
        delay=delay,
        params={
            "db": "pmc",
            "term": query,
            "retmax": max(1, min(100, int(retmax))),
            "retstart": max(0, int(retstart)),
            "retmode": "json",
            "sort": "pub date",
        },
    )
    if r.status_code != 200:
        return {"status_code": r.status_code, "count": 0, "ids": []}
    data = r.json().get("esearchresult") or {}
    return {
        "status_code": 200,
        "count": int(data.get("count") or 0),
        "ids": list(data.get("idlist") or []),
    }


async def ncbi_pmc_efetch_xml(
    client: httpx.AsyncClient,
    pmc_ids: list[str],
    delay: float = 0.4,
) -> str | None:
    """Fetch full JATS XML article set from NCBI E-utilities ``efetch.fcgi``."""
    clean_ids = [str(i).upper().replace("PMC", "").strip() for i in pmc_ids if str(i).strip()]
    if not clean_ids:
        return None
    r = await _request_with_retry(
        client,
        "GET",
        f"{NCBI_EUTILS_BASE}/efetch.fcgi",
        delay=delay,
        params={"db": "pmc", "id": ",".join(clean_ids), "retmode": "xml"},
    )
    if r.status_code != 200 or "<article" not in (r.text or "")[:2000]:
        return None
    return r.text


async def europe_pmc_search(
    client: httpx.AsyncClient,
    query: str,
    page_size: int = 10,
    cursor_mark: str = "*",
    delay: float = 0.4,
) -> dict[str, Any]:
    """Search Europe PMC REST API with ``resultType=core``."""
    r = await _request_with_retry(
        client,
        "GET",
        f"{EUROPE_PMC_BASE}/search",
        delay=delay,
        params={
            "query": query,
            "format": "json",
            "resultType": "core",
            "pageSize": max(1, min(100, int(page_size))),
            "cursorMark": cursor_mark or "*",
        },
    )
    if r.status_code != 200:
        return {"status_code": r.status_code, "hit_count": 0, "next_cursor": None, "results": []}
    data = r.json()
    rl = (data.get("resultList") or {}).get("result") or []
    return {
        "status_code": 200,
        "hit_count": int(data.get("hitCount") or 0),
        "next_cursor": data.get("nextCursorMark"),
        "results": rl,
    }


async def europe_pmc_fulltext_xml(
    client: httpx.AsyncClient,
    pmcid: str,
    delay: float = 0.4,
) -> str | None:
    """Fetch full JATS XML from Europe PMC for an open-access PMCID."""
    pid = str(pmcid or "").strip().upper()
    if not pid:
        return None
    if not pid.startswith("PMC"):
        pid = f"PMC{pid}"
    try:
        r = await _request_with_retry(
            client,
            "GET",
            f"{EUROPE_PMC_BASE}/{pid}/fullTextXML",
            delay=delay,
            retries=1,
        )
        if r.status_code == 200 and "<article" in (r.text or "")[:2000]:
            return r.text
    except httpx.HTTPError:
        return None
    return None


async def biorxiv_details_search(
    client: httpx.AsyncClient,
    server: str,
    date_from: str,
    date_to: str,
    cursor: int = 0,
    delay: float = 0.6,
) -> dict[str, Any]:
    """Query Cold Spring Harbor Content API for ``medrxiv`` or ``biorxiv``."""
    srv = "medrxiv" if "medrxiv" in server.lower() else "biorxiv"
    url = f"{BIORXIV_API_BASE}/{srv}/{date_from}/{date_to}/{max(0, int(cursor))}/json"
    r = await _request_with_retry(client, "GET", url, delay=delay)
    if r.status_code != 200:
        return {"status_code": r.status_code, "total": 0, "collection": []}
    data = r.json()
    msgs = data.get("messages") or [{}]
    total = int((msgs[0] or {}).get("total") or 0)
    return {
        "status_code": 200,
        "total": total,
        "collection": list(data.get("collection") or []),
    }


async def crossref_works_search(
    client: httpx.AsyncClient,
    query: str,
    prefix: str | None = None,
    work_type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    rows: int = 10,
    offset: int = 0,
    delay: float = 0.5,
) -> dict[str, Any]:
    """Query Crossref REST API with optional DOI prefix, type, and date filters."""
    filters: list[str] = []
    if prefix:
        filters.append(f"prefix:{prefix}")
    if work_type:
        filters.append(f"type:{work_type}")
    if date_from:
        filters.append(f"from-pub-date:{date_from}")
    if date_to:
        filters.append(f"until-pub-date:{date_to}")
    params: dict[str, Any] = {
        "rows": max(1, min(100, int(rows))),
        "offset": max(0, int(offset)),
    }
    if query:
        params["query"] = query
    if filters:
        params["filter"] = ",".join(filters)
    r = await _request_with_retry(client, "GET", CROSSREF_BASE, delay=delay, params=params)
    if r.status_code != 200:
        return {"status_code": r.status_code, "total": 0, "items": []}
    msg = (r.json().get("message") or {})
    return {
        "status_code": 200,
        "total": int(msg.get("total-results") or 0),
        "items": list(msg.get("items") or []),
    }


async def zenodo_records_search(
    client: httpx.AsyncClient,
    query: str,
    size: int = 10,
    page: int = 1,
    delay: float = 0.5,
) -> dict[str, Any]:
    """Query Zenodo REST API for open-access publications."""
    r = await _request_with_retry(
        client,
        "GET",
        ZENODO_BASE,
        delay=delay,
        params={
            "q": query,
            "type": "publication",
            "access_status": "open",
            "size": max(1, min(100, int(size))),
            "page": max(1, int(page)),
        },
    )
    if r.status_code != 200:
        return {"status_code": r.status_code, "total": 0, "hits": []}
    data = r.json()
    hits_obj = data.get("hits") or {}
    return {
        "status_code": 200,
        "total": int(hits_obj.get("total") or 0),
        "hits": list(hits_obj.get("hits") or []),
    }


async def crossref_work_by_doi(
    client: httpx.AsyncClient,
    doi: str,
    delay: float = 0.4,
) -> dict[str, Any] | None:
    """Fetch a single Crossref work record by DOI."""
    clean_doi = (doi or "").strip()
    if not clean_doi:
        return None
    r = await _request_with_retry(client, "GET", f"{CROSSREF_BASE}/{clean_doi}", delay=delay, retries=1)
    if r.status_code != 200:
        return None
    msg = (r.json().get("message") or {})
    return msg if isinstance(msg, dict) and msg else None


async def preprints_org_rss_feed(
    client: httpx.AsyncClient,
    subject_slug: str = "medicine-and-pharmacology",
    delay: float = 0.6,
) -> dict[str, Any]:
    """Fetch official Preprints.org RSS 2.0 feed (respects robots.txt; no /search* scraping)."""
    slug = (subject_slug or "newest").strip().strip("/")
    url = f"https://www.preprints.org/rss/{slug}.xml"
    r = await _request_with_retry(client, "GET", url, delay=delay, retries=1)
    return {"status_code": r.status_code, "url": str(r.url), "xml": r.text if r.status_code == 200 else ""}


async def preprints_org_subject_page(
    client: httpx.AsyncClient,
    subject_slug: str = "medicine-and-pharmacology",
    page: int = 1,
    delay: float = 0.7,
) -> dict[str, Any]:
    """Fetch server-rendered Preprints.org subject browse HTML (no Akamai bypass)."""
    slug = (subject_slug or "medicine-and-pharmacology").strip().strip("/")
    url = f"https://www.preprints.org/subject/browse/{slug}"
    params = {"page": max(1, int(page))} if int(page) > 1 else None
    r = await _request_with_retry(client, "GET", url, delay=delay, retries=1, params=params)
    html = r.text if r.status_code == 200 else ""
    gated = "akamai-logo" in html.lower() or "bm-verify" in html.lower()
    return {"status_code": r.status_code, "url": str(r.url), "gated": gated, "html": "" if gated else html}


async def preprints_org_sitemap_index(
    client: httpx.AsyncClient,
    delay: float = 0.6,
) -> dict[str, Any]:
    """Fetch official Preprints.org sitemap index XML."""
    r = await _request_with_retry(client, "GET", "https://www.preprints.org/sitemap/index.xml", delay=delay, retries=1)
    return {"status_code": r.status_code, "xml": r.text if r.status_code == 200 else ""}


async def fetch_public_html(
    client: httpx.AsyncClient,
    url: str,
    delay: float = 0.5,
) -> dict[str, Any]:
    """Fetch a public article landing page cleanly (flags Akamai/Cloudflare challenges)."""
    r = await _request_with_retry(client, "GET", url, delay=delay, retries=1)
    html = r.text if r.status_code == 200 else ""
    low = (html or "")[:4000].lower()
    gated = any(k in low for k in ("akamai-logo", "bm-verify", "just a moment", "cf-browser-verification", "attention required"))
    return {"status_code": r.status_code, "final_url": str(r.url), "gated": gated, "html": "" if gated else html}


async def figshare_articles_search(
    client: httpx.AsyncClient,
    query: str,
    page_size: int = 10,
    page: int = 1,
    item_type: int | None = None,
    delay: float = 0.5,
) -> dict[str, Any]:
    """Search Figshare REST API v2 (optional ``item_type=12`` for preprints)."""
    body: dict[str, Any] = {
        "search_for": query,
        "page_size": max(1, min(100, int(page_size))),
        "page": max(1, int(page)),
    }
    if item_type is not None:
        body["item_type"] = int(item_type)
    r = await _request_with_retry(
        client,
        "POST",
        f"{FIGSHARE_BASE}/articles/search",
        delay=delay,
        json=body,
    )
    if r.status_code != 200:
        return {"status_code": r.status_code, "items": []}
    items = r.json()
    return {"status_code": 200, "items": items if isinstance(items, list) else []}


async def figshare_article_detail(
    client: httpx.AsyncClient,
    article_id: int | str,
    delay: float = 0.4,
) -> dict[str, Any] | None:
    """Fetch full Figshare article record including authors, DOI, and files/PDF URLs."""
    r = await _request_with_retry(
        client,
        "GET",
        f"{FIGSHARE_BASE}/articles/{article_id}",
        delay=delay,
        retries=1,
    )
    if r.status_code != 200:
        return None
    data = r.json()
    return data if isinstance(data, dict) else None


async def osf_preprints_search(
    client: httpx.AsyncClient,
    page_size: int = 10,
    page: int = 1,
    delay: float = 0.6,
) -> dict[str, Any]:
    """Query OSF v2 preprints endpoint (gracefully returns status on HTTP 500)."""
    r = await _request_with_retry(
        client,
        "GET",
        f"{OSF_BASE}/preprints/",
        delay=delay,
        retries=1,
        params={"page[size]": max(1, min(50, int(page_size))), "page": max(1, int(page))},
    )
    if r.status_code != 200:
        return {"status_code": r.status_code, "data": []}
    data = r.json()
    return {"status_code": 200, "data": list(data.get("data") or [])}


async def scielo_articlemeta_identifiers(
    client: httpx.AsyncClient,
    limit: int = 10,
    offset: int = 0,
    collection: str | None = None,
    delay: float = 0.5,
) -> dict[str, Any]:
    """List article identifiers from official SciELO ArticleMeta API."""
    params: dict[str, Any] = {"limit": max(1, min(50, int(limit))), "offset": max(0, int(offset))}
    if collection:
        params["collection"] = collection
    r = await _request_with_retry(
        client,
        "GET",
        f"{SCIELO_ARTICLEMETA_BASE}/article/identifiers/",
        delay=delay,
        retries=1,
        params=params,
    )
    if r.status_code != 200:
        return {"status_code": r.status_code, "objects": []}
    return {"status_code": 200, "objects": list(r.json().get("objects") or [])}


async def scielo_articlemeta_detail(
    client: httpx.AsyncClient,
    code: str,
    collection: str = "scl",
    delay: float = 0.4,
) -> dict[str, Any] | None:
    """Fetch a single SciELO article metadata JSON from ArticleMeta API."""
    r = await _request_with_retry(
        client,
        "GET",
        f"{SCIELO_ARTICLEMETA_BASE}/article/",
        delay=delay,
        retries=1,
        params={"code": code, "collection": collection},
    )
    if r.status_code != 200:
        return None
    data = r.json()
    return data if isinstance(data, dict) else None
