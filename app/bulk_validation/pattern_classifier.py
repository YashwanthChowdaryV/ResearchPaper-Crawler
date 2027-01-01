"""Six-pattern site classifier reusing existing ResearchReach detectors & profiles."""
from __future__ import annotations

import asyncio
import csv
import re
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from app.api_index_profiles import resolve_api_index_spec
from app.bulk_validation.validation_config import (
    CLASSIFICATION_COLUMNS,
    CLASSIFY_TIMEOUT_SECONDS,
    PATTERN_ENGINE_MAP,
    PATTERN_SUMMARY_COLUMNS,
)
from app.custom_archive_adapters import identify_custom_archive
from app.js_profiles import resolve_js_profile
from app.js_site_detector import detect_access_restriction, detect_js_frameworks, count_article_signals
from app.ojs import OJSCrawler, detect_anti_bot_challenge
from app.publisher_adapters import identify_publisher_platform
from app.repository_profiles import resolve_repository_spec

PROBE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

_VERIFIED_PUBLISHER_DOMAINS = (
    "termedia.pl",
    "hogrefe.com",
    "thejns.org",
    "ingentaconnect.com",
    "scholarlypublishingcollective.org",
    "pensoft.net",
    "medwinpublishers.com",
    "thescipub.com",
    "viamedica.pl",
    "neurology.org",
    "plos.org",
    "biomedcentral.com",
    "cureus.com",
    "frontiersin.org",
    "ijmr.org.in",
    "sciltp.com",
)

_VERIFIED_CUSTOM_ARCHIVE_DOMAINS = (
    "czasopisma.pan.pl",
    "ajns.paans.org",
    "aucpp.ro",
    "southsudanmedicaljournal.com",
    "mppt.hu",
    "insights.eaipp.org",
    "journal.psyntegra.com",
    "cliospsyche.org",
    "tqmp.org",
    "sciencexcel.com",
    "jelsciences.com",
    "ojafr.ir",
    "japsonline.com",
    "reseaprojournals.com",
    "foodchemistryjournal.com",
    "pediatriconcall.com",
    "reesme.com",
    "neuralpress.org",
)

_VERIFIED_JS_SPA_DOMAINS = (
    "scholasticahq.com",
    "najp.us",
)

_OJS_URL_RE = re.compile(
    r"(/index\.php/[^/?#]+(?:/(?:en|it|es|fr|pt|de))?/(?:issue|article|catalog|search|about)|"
    r"/index\.php/[^/?#]+/?$|"
    r"/issue/(?:archive|archives|view/\d+)|"
    r"/article/view/\d+)",
    re.I,
)


def _match_domain(host: str, domains: tuple[str, ...]) -> str | None:
    h = (host or "").lower().removeprefix("www.")
    for d in domains:
        dl = d.lower()
        if h == dl or h.endswith("." + dl):
            return dl
    return None


def classify_site_offline(url: str) -> dict[str, Any] | None:
    """Fast deterministic classification against verified adapters/profiles (no network)."""
    if not url:
        return {
            "detected_pattern": "UNCLASSIFIED",
            "assigned_engine": "",
            "adapter_or_profile": "",
            "detection_confidence": 0.0,
            "detection_source": "invalid_url",
            "direct_probe_status": "NOT_PROBED",
            "signals": ["missing_or_invalid_url"],
        }

    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    path = (parsed.path or "").lower()

    if path.endswith(".pdf"):
        return {
            "detected_pattern": "UNCLASSIFIED",
            "assigned_engine": "",
            "adapter_or_profile": "direct_pdf_file",
            "detection_confidence": 0.95,
            "detection_source": "url_structure",
            "direct_probe_status": "NOT_PROBED",
            "signals": ["url_ends_with_pdf"],
        }

    # Pattern 6 verified JS-required SPAs (highest specificity: Scholastica / NAJP Angular SPA).
    js_hit = _match_domain(host, _VERIFIED_JS_SPA_DOMAINS)
    if js_hit:
        prof = resolve_js_profile(url)
        return {
            "detected_pattern": "PATTERN_6_JAVASCRIPT",
            "assigned_engine": "javascript",
            "adapter_or_profile": prof.profile_id,
            "detection_confidence": 0.96,
            "detection_source": "verified_profile",
            "direct_probe_status": "NOT_PROBED",
            "signals": [f"js_spa_domain:{js_hit}", f"arch:{prof.architecture}"],
        }

    # Pattern 2 verified publisher adapters.
    pub_hit = _match_domain(host, _VERIFIED_PUBLISHER_DOMAINS)
    if pub_hit:
        ident = identify_publisher_platform(url)
        return {
            "detected_pattern": "PATTERN_2_PUBLISHER",
            "assigned_engine": "publisher",
            "adapter_or_profile": f"{ident['platform']}:{ident['adapter']}",
            "detection_confidence": ident["confidence"],
            "detection_source": "verified_profile",
            "direct_probe_status": "NOT_PROBED",
            "signals": ident["signals"] or [f"publisher_domain:{pub_hit}"],
        }

    # Pattern 3 verified custom HTML/PHP archives.
    ca_hit = _match_domain(host, _VERIFIED_CUSTOM_ARCHIVE_DOMAINS)
    if ca_hit:
        ident = identify_custom_archive(url)
        return {
            "detected_pattern": "PATTERN_3_CUSTOM_ARCHIVE",
            "assigned_engine": "custom_archive",
            "adapter_or_profile": f"{ident['technology']}:{ident['adapter']}",
            "detection_confidence": ident["confidence"],
            "detection_source": "verified_profile",
            "direct_probe_status": "NOT_PROBED",
            "signals": ident["signals"] or [f"custom_archive_domain:{ca_hit}"],
        }

    # Pattern 4 verified medical repositories & preprint servers.
    repo_spec = resolve_repository_spec(url)
    if repo_spec is not None:
        return {
            "detected_pattern": "PATTERN_4_MEDICAL_REPOSITORY",
            "assigned_engine": "medical_repository",
            "adapter_or_profile": f"{repo_spec.repository_id}:{repo_spec.adapter_key}",
            "detection_confidence": 0.95,
            "detection_source": "verified_profile",
            "direct_probe_status": "NOT_PROBED",
            "signals": [f"repository_spec:{repo_spec.repository_id}"],
        }

    # Pattern 5 verified unauthenticated API-first literature indexes.
    api_spec = resolve_api_index_spec(url)
    if api_spec is not None:
        return {
            "detected_pattern": "PATTERN_5_API_INDEX",
            "assigned_engine": "api_index",
            "adapter_or_profile": f"{api_spec.source_id}:{api_spec.adapter_key}",
            "detection_confidence": 0.95,
            "detection_source": "verified_profile",
            "direct_probe_status": "NOT_PROBED",
            "signals": [f"api_index_spec:{api_spec.source_id}"],
        }

    # Pattern 6 verified international platform families (non-publisher-adapter domains).
    js_prof = resolve_js_profile(url)
    if js_prof.profile_id != "generic_js":
        return {
            "detected_pattern": "PATTERN_6_JAVASCRIPT",
            "assigned_engine": "javascript",
            "adapter_or_profile": js_prof.profile_id,
            "detection_confidence": 0.92,
            "detection_source": "verified_profile",
            "direct_probe_status": "NOT_PROBED",
            "signals": [f"js_profile:{js_prof.profile_id}", f"class:{js_prof.classification}"],
        }

    # Strong URL-structure match for OJS (will be confirmed live when probing enabled).
    if _OJS_URL_RE.search(url):
        return {
            "detected_pattern": "PATTERN_1_OJS",
            "assigned_engine": "ojs",
            "adapter_or_profile": "OJS_URL_CANDIDATE",
            "detection_confidence": 0.80,
            "detection_source": "url_structure",
            "direct_probe_status": "NOT_PROBED",
            "signals": ["ojs_url_pattern"],
        }

    return None


def classify_from_html(url: str, status_code: int | None, html_text: str, final_url: str, headers: dict[str, str]) -> dict[str, Any]:
    """Classify an unfamiliar site using live HTML + all existing ResearchReach detectors."""
    probe_status = f"HTTP_{status_code}" if status_code is not None else "UNREACHABLE"
    restriction = detect_access_restriction(status_code, html_text)
    if restriction:
        probe_status = restriction
    elif html_text and detect_anti_bot_challenge(html_text):
        probe_status = "ANTI_BOT_CHALLENGE"

    # Re-check final redirected URL against verified offline specs first.
    if final_url and final_url != url:
        redir_cls = classify_site_offline(final_url)
        if redir_cls and redir_cls["detection_source"] == "verified_profile":
            redir_cls["direct_probe_status"] = probe_status
            redir_cls["signals"] = list(redir_cls["signals"]) + [f"redirected_to:{urlparse(final_url).netloc}"]
            return redir_cls

    soup = BeautifulSoup(html_text or "", "lxml") if html_text else BeautifulSoup("", "lxml")
    signals: list[str] = []

    # 1. Existing OJS detector.
    ojs_det = OJSCrawler().detect_ojs(soup, final_url or url)
    ojs_signals = list(ojs_det.get("signals") or [])
    has_strong_ojs = (
        "OJS generator metadata" in ojs_signals
        or ojs_det.get("platform") in ("OJS_2X", "OJS_3X", "OJS_CATALOG")
        or ("OJS issue route" in ojs_signals and "OJS article route" in ojs_signals)
        or (_OJS_URL_RE.search(url or "") and bool(ojs_signals))
    )
    if has_strong_ojs:
        return {
            "detected_pattern": "PATTERN_1_OJS",
            "assigned_engine": "ojs",
            "adapter_or_profile": f"{ojs_det.get('platform')}:{ojs_det.get('page_type')}",
            "detection_confidence": float(ojs_det.get("confidence") or 0.85),
            "detection_source": "live_html_probe",
            "direct_probe_status": probe_status,
            "signals": ojs_signals,
        }

    # 2. Check Scholastica / JS SPA signatures in HTML (e.g., jaacapconnect.org).
    low = (html_text or "")[:120000].lower()
    frameworks = detect_js_frameworks(html_text)
    art_sig = count_article_signals(html_text)
    if "scholastica" in low and ("ng-version=" in low or "<app-root" in low or "journal-website" in low):
        return {
            "detected_pattern": "PATTERN_6_JAVASCRIPT",
            "assigned_engine": "javascript",
            "adapter_or_profile": "scholastica_angular",
            "detection_confidence": 0.94,
            "detection_source": "live_html_probe",
            "direct_probe_status": probe_status,
            "signals": ["html:scholastica_angular_spa"] + frameworks,
        }

    # 3. Existing Publisher detector.
    pub_det = identify_publisher_platform(final_url or url, html_text, soup=soup)
    if pub_det["platform"] not in ("UNKNOWN", "SCHOLARLY_HTML_GENERIC") and pub_det["confidence"] >= 0.72:
        return {
            "detected_pattern": "PATTERN_2_PUBLISHER",
            "assigned_engine": "publisher",
            "adapter_or_profile": f"{pub_det['platform']}:{pub_det['adapter']}",
            "detection_confidence": float(pub_det["confidence"]),
            "detection_source": "live_html_probe",
            "direct_probe_status": probe_status,
            "signals": list(pub_det.get("signals") or []),
        }

    # 4. JS-required SPA (empty shell / Angular / Ember / Vue / Next with zero static article links).
    if frameworks and art_sig["article_links"] == 0 and art_sig["text_length"] < 2500 and not restriction:
        return {
            "detected_pattern": "PATTERN_6_JAVASCRIPT",
            "assigned_engine": "javascript",
            "adapter_or_profile": "generic_js",
            "detection_confidence": 0.78,
            "detection_source": "live_html_probe",
            "direct_probe_status": probe_status,
            "signals": [f"fw:{f}" for f in frameworks] + [f"text_len:{art_sig['text_length']}"],
        }

    # 5. Blocked/restricted OJS URLs must NOT be misclassified as generic PHP via '/index.php/'.
    if _OJS_URL_RE.search(url or "") and restriction:
        return {
            "detected_pattern": "PATTERN_1_OJS",
            "assigned_engine": "ojs",
            "adapter_or_profile": "OJS_URL_CANDIDATE",
            "detection_confidence": 0.78,
            "detection_source": "url_structure_plus_probe",
            "direct_probe_status": probe_status,
            "signals": ["ojs_url_pattern", f"probe:{restriction}"] + ojs_signals,
        }

    # 6. Existing Custom Archive detector (WordPress / PHP / HTML PDF table).
    ca_det = identify_custom_archive(final_url or url, html_text, headers=headers, soup=soup)
    is_ojs_php_false_positive = bool(
        ca_det["adapter"] == "php_query_archive"
        and ca_det["technology"] == "PHP_CUSTOM"
        and _OJS_URL_RE.search(url or "")
    )
    if ca_det["adapter"] != "generic_custom" and ca_det["confidence"] >= 0.70 and not is_ojs_php_false_positive:
        return {
            "detected_pattern": "PATTERN_3_CUSTOM_ARCHIVE",
            "assigned_engine": "custom_archive",
            "adapter_or_profile": f"{ca_det['technology']}:{ca_det['adapter']}",
            "detection_confidence": float(ca_det["confidence"]),
            "detection_source": "live_html_probe",
            "direct_probe_status": probe_status,
            "signals": list(ca_det.get("signals") or []),
        }

    # 7. Weak URL/HTML OJS fallback (e.g. blocked or partial OJS URL).
    if _OJS_URL_RE.search(url or ""):
        signals.append("ojs_url_pattern")
        if restriction:
            signals.append(f"probe:{restriction}")
        return {
            "detected_pattern": "PATTERN_1_OJS",
            "assigned_engine": "ojs",
            "adapter_or_profile": "OJS_URL_CANDIDATE",
            "detection_confidence": 0.70,
            "detection_source": "url_structure_plus_probe",
            "direct_probe_status": probe_status,
            "signals": signals + ojs_signals,
        }

    # 7. Generic scholarly HTML with citation metadata -> Publisher generic.
    if pub_det["platform"] == "SCHOLARLY_HTML_GENERIC":
        return {
            "detected_pattern": "PATTERN_2_PUBLISHER",
            "assigned_engine": "publisher",
            "adapter_or_profile": "SCHOLARLY_HTML_GENERIC:generic",
            "detection_confidence": 0.65,
            "detection_source": "live_html_probe",
            "direct_probe_status": probe_status,
            "signals": list(pub_det.get("signals") or []),
        }

    # 8. Reachable custom HTML/archive page with links -> NEEDS_REVIEW / custom_archive fallback?
    # Per instructions: do not force unsupported websites into a pattern.
    signals.append(f"probe:{probe_status}")
    if frameworks:
        signals.extend(f"fw:{f}" for f in frameworks)
    if art_sig["article_links"] > 0 or art_sig["pdf_links"] > 0:
        signals.append(f"art_links:{art_sig['article_links']},pdf_links:{art_sig['pdf_links']}")
        return {
            "detected_pattern": "NEEDS_REVIEW",
            "assigned_engine": "",
            "adapter_or_profile": "unknown_scholarly_site",
            "detection_confidence": 0.35,
            "detection_source": "live_html_probe",
            "direct_probe_status": probe_status,
            "signals": signals,
        }

    return {
        "detected_pattern": "NEEDS_REVIEW" if restriction else "UNCLASSIFIED",
        "assigned_engine": "",
        "adapter_or_profile": "",
        "detection_confidence": 0.0,
        "detection_source": "live_html_probe",
        "direct_probe_status": probe_status,
        "signals": signals,
    }


async def _probe_url(client: httpx.AsyncClient, url: str) -> tuple[int | None, str, str, dict[str, str], str | None]:
    try:
        resp = await client.get(url)
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        ct = hdrs.get("content-type", "")
        text = resp.text[:150000] if ("html" in ct or "xml" in ct or not ct) else ""
        return resp.status_code, text, str(resp.url), hdrs, None
    except Exception as exc:
        return None, "", url, {}, f"{type(exc).__name__}: {str(exc)[:120]}"


async def classify_inventory(
    inventory: list[dict[str, Any]],
    live_probe: bool = True,
    concurrency: int = 6,
    timeout_seconds: float = CLASSIFY_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Classify every inventory item and update ``detected_pattern`` / ``assigned_engine`` in place."""
    sem = asyncio.Semaphore(max(1, concurrency))
    results: list[dict[str, Any]] = []

    async with httpx.AsyncClient(headers=PROBE_HEADERS, timeout=timeout_seconds, follow_redirects=True) as client:
        async def _classify_one(item: dict[str, Any]) -> dict[str, Any]:
            url = item.get("normalized_url") or ""
            inv_status = item.get("inventory_status") or "ACTIVE"
            if inv_status == "DUPLICATE_URL":
                return {
                    "site_id": item["site_id"],
                    "source_workbook": item["source_workbook"],
                    "source_sheet": item["source_sheet"],
                    "source_row": item["source_row"],
                    "site_name": item["site_name"],
                    "original_url": item["original_url"],
                    "normalized_url": url,
                    "detected_pattern": "DUPLICATE_SKIPPED",
                    "assigned_engine": "",
                    "adapter_or_profile": "",
                    "detection_confidence": 1.0,
                    "detection_source": "deduplication",
                    "direct_probe_status": "SKIPPED_DUPLICATE",
                    "signals": "duplicate_url",
                    "notes": item.get("notes", ""),
                }

            offline = classify_site_offline(url)
            if offline and offline["detection_source"] in ("verified_profile", "invalid_url", "url_structure") and (
                not live_probe or offline["detection_source"] != "url_structure" or offline["detected_pattern"] == "UNCLASSIFIED"
            ):
                cls = offline
            elif not live_probe:
                cls = offline or {
                    "detected_pattern": "UNCLASSIFIED",
                    "assigned_engine": "",
                    "adapter_or_profile": "",
                    "detection_confidence": 0.0,
                    "detection_source": "offline_only",
                    "direct_probe_status": "NOT_PROBED",
                    "signals": ["no_offline_match"],
                }
            else:
                async with sem:
                    sc, html, final_url, hdrs, err = await _probe_url(client, url)
                if err:
                    cls = offline or {
                        "detected_pattern": "NEEDS_REVIEW",
                        "assigned_engine": "",
                        "adapter_or_profile": "",
                        "detection_confidence": 0.0,
                        "detection_source": "live_probe_error",
                        "direct_probe_status": "UNREACHABLE",
                        "signals": [err],
                    }
                    if offline:
                        cls["direct_probe_status"] = "UNREACHABLE"
                        cls["signals"] = list(cls["signals"]) + [err]
                else:
                    cls = classify_from_html(url, sc, html, final_url, hdrs)

            item["detected_pattern"] = cls["detected_pattern"]
            item["assigned_engine"] = cls["assigned_engine"]
            return {
                "site_id": item["site_id"],
                "source_workbook": item["source_workbook"],
                "source_sheet": item["source_sheet"],
                "source_row": item["source_row"],
                "site_name": item["site_name"],
                "original_url": item["original_url"],
                "normalized_url": url,
                "detected_pattern": cls["detected_pattern"],
                "assigned_engine": cls["assigned_engine"],
                "adapter_or_profile": cls["adapter_or_profile"],
                "detection_confidence": cls["detection_confidence"],
                "detection_source": cls["detection_source"],
                "direct_probe_status": cls["direct_probe_status"],
                "signals": "; ".join(str(s) for s in (cls.get("signals") or [])),
                "notes": item.get("notes", ""),
            }

        results = list(await asyncio.gather(*(_classify_one(it) for it in inventory)))

    return results


def write_classification_csvs(
    classifications: list[dict[str, Any]],
    classification_csv: Path | str,
    summary_csv: Path | str,
) -> tuple[Path, Path]:
    c_path = Path(classification_csv)
    c_path.parent.mkdir(parents=True, exist_ok=True)
    with open(c_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=CLASSIFICATION_COLUMNS)
        writer.writeheader()
        writer.writerows(classifications)

    total_counts = Counter(r["detected_pattern"] for r in classifications)
    ordered_keys = list(PATTERN_ENGINE_MAP.keys()) + ["UNCLASSIFIED", "NEEDS_REVIEW", "DUPLICATE_SKIPPED"]
    extra_keys = sorted(k for k in total_counts if k not in ordered_keys)
    s_path = Path(summary_csv)
    s_path.parent.mkdir(parents=True, exist_ok=True)
    with open(s_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=PATTERN_SUMMARY_COLUMNS)
        writer.writeheader()
        for pat in ordered_keys + extra_keys:
            cnt = total_counts.get(pat, 0)
            if cnt == 0 and pat not in PATTERN_ENGINE_MAP and pat not in ("UNCLASSIFIED", "NEEDS_REVIEW"):
                continue
            active = sum(
                1 for r in classifications
                if r["detected_pattern"] == pat and r["detected_pattern"] != "DUPLICATE_SKIPPED"
            )
            note = ""
            if pat == "DUPLICATE_SKIPPED":
                note = "Duplicate normalized URL preserved for traceability"
            elif pat in ("UNCLASSIFIED", "NEEDS_REVIEW"):
                note = "Requires manual review; not forced into an unsupported engine"
            writer.writerow({
                "pattern": pat,
                "engine": PATTERN_ENGINE_MAP.get(pat, ""),
                "total_sites": cnt,
                "unique_active_sites": active,
                "notes": note,
            })
    return c_path, s_path
