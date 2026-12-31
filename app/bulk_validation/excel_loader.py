"""Load all websites across every worksheet of every attached Excel workbook."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import openpyxl

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
_TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
}
_HEADER_KEYWORDS = {"country", "link", "url", "website", "journal", "site", "pattern", "keyword", "notes", "status"}


def normalize_url(raw_url: str) -> str:
    """Normalize tracking params/whitespace/fragments without mutating the original URL."""
    url = (raw_url or "").strip()
    if not url:
        return ""
    if not re.match(r"^https?://", url, re.I):
        if "." in url and " " not in url:
            url = "https://" + url
        else:
            return ""
    parsed = urlparse(url)
    if not parsed.netloc:
        return ""
    # Strip PHPSESSID-style session tokens and utm tracking params safely.
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_PARAMS and k.lower() != "phpsessid"
    ]
    path = parsed.path or "/"
    # Also strip '&PHPSESSID=...' appended straight onto path without '?' (seen in hippocampus.de).
    path = re.sub(r"&PHPSESSID=[^&/?#]*", "", path, flags=re.I)
    if path != "/":
        path = path.rstrip("/")
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    return urlunparse((scheme, netloc, path, "", urlencode(kept_params), ""))


def _derive_site_name(url: str, label_hint: str = "") -> str:
    hint = re.sub(r"\s+", " ", (label_hint or "")).strip()
    parsed = urlparse(url or "")
    host = (parsed.netloc or "").lower().removeprefix("www.")
    # Include journal slug if recognizable so multi-journal hosts stay distinguishable.
    parts = [p for p in (parsed.path or "").split("/") if p]
    slug = ""
    if "index.php" in parts:
        idx = parts.index("index.php")
        if idx + 1 < len(parts) and parts[idx + 1].lower() not in {"en", "it", "es", "fr", "issue", "article", "catalog"}:
            slug = parts[idx + 1]
    elif parts and parts[0].lower() not in {"archive", "archives", "issues", "main", "en", "index.html", "index.php"}:
        slug = parts[0]
        if slug.lower() in {"journals", "journal", "content", "loi"} and len(parts) >= 2:
            slug = f"{slug}/{parts[1]}"
    base = f"{host}/{slug}" if slug else host
    if hint and len(hint) > 3 and hint.lower() not in _HEADER_KEYWORDS and "{" not in hint:
        if len(hint.split()) <= 5 and hint.lower() != host:
            return f"{base} ({hint})"
    return base or hint or "unknown"


def _extract_url_from_cell(cell: openpyxl.cell.cell.Cell) -> str:
    if cell.hyperlink and cell.hyperlink.target:
        target = str(cell.hyperlink.target).strip()
        if re.match(r"^https?://", target, re.I):
            return target
    val = cell.value
    if val is None:
        return ""
    text = str(val).strip()
    m = _URL_RE.search(text)
    return m.group(0).rstrip(".,;)") if m else ""


def _is_header_row(values: list[str]) -> bool:
    non_empty = [v.strip().lower() for v in values if v and v.strip()]
    if not non_empty:
        return False
    if any(_URL_RE.search(v) for v in non_empty):
        return False
    matches = sum(1 for v in non_empty if any(k == v or k in v.split() for k in _HEADER_KEYWORDS))
    return matches >= 1


def load_workbooks(excel_dir: Path | str) -> list[dict[str, Any]]:
    """Read every worksheet of every ``.xlsx`` file in ``excel_dir``."""
    directory = Path(excel_dir)
    if not directory.is_dir():
        raise FileNotFoundError(f"Excel directory not found: {directory}")

    workbooks = sorted(p for p in directory.glob("*.xlsx") if not p.name.startswith("~$"))
    if not workbooks:
        raise FileNotFoundError(f"No .xlsx workbooks found in: {directory}")

    raw_rows: list[dict[str, Any]] = []
    for wb_path in workbooks:
        wb = openpyxl.load_workbook(wb_path, data_only=True)
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            header_map: dict[str, int] = {}
            for r_idx in range(1, ws.max_row + 1):
                cells = [ws.cell(r_idx, c_idx) for c_idx in range(1, ws.max_column + 1)]
                str_vals = [str(c.value).strip() if c.value is not None else "" for c in cells]
                if not any(str_vals) and not any(c.hyperlink for c in cells):
                    continue

                # Detect header row once at top of sheet.
                if r_idx == 1 and _is_header_row(str_vals):
                    for idx, sv in enumerate(str_vals):
                        low = sv.lower()
                        if low in {"link", "url", "website", "journal url"}:
                            header_map["url"] = idx
                        elif low in {"country", "name", "journal", "site_name", "site name"}:
                            header_map["label"] = idx
                        elif low in {"pattern", "existing_pattern", "classification"}:
                            header_map["pattern"] = idx
                        elif low in {"keyword", "keywords"}:
                            header_map["keyword"] = idx
                        elif low in {"notes", "note", "status", "comments"}:
                            header_map["notes"] = idx
                    continue

                # Find URL cell (preferred header column, else scan row).
                original_url = ""
                url_col = -1
                if "url" in header_map and header_map["url"] < len(cells):
                    cand = _extract_url_from_cell(cells[header_map["url"]])
                    if cand:
                        original_url = cand
                        url_col = header_map["url"]
                if not original_url:
                    for idx, cell in enumerate(cells):
                        cand = _extract_url_from_cell(cell)
                        if cand:
                            original_url = cand
                            url_col = idx
                            break

                # Collect label / notes / pattern / keyword from non-URL cells.
                label_hint = ""
                existing_pattern = ""
                row_keyword = ""
                notes_parts: list[str] = []

                if "label" in header_map and header_map["label"] < len(str_vals):
                    label_hint = str_vals[header_map["label"]]
                if "pattern" in header_map and header_map["pattern"] < len(str_vals):
                    existing_pattern = str_vals[header_map["pattern"]]
                if "keyword" in header_map and header_map["keyword"] < len(str_vals):
                    row_keyword = str_vals[header_map["keyword"]]
                if "notes" in header_map and header_map["notes"] < len(str_vals) and str_vals[header_map["notes"]]:
                    notes_parts.append(str_vals[header_map["notes"]])

                # Preserve stray status/note columns (e.g. col G 'pending' / 'pend' in workbook 1).
                for idx, val in enumerate(str_vals):
                    if not val or idx == url_col:
                        continue
                    if idx in header_map.values():
                        continue
                    if not label_hint and idx == 0 and len(val) <= 45:
                        label_hint = val
                    else:
                        notes_parts.append(val)

                if label_hint and label_hint.lower() not in _HEADER_KEYWORDS and label_hint not in notes_parts:
                    if not ("name" in header_map):
                        notes_parts.insert(0, f"country_or_label={label_hint}")

                if not original_url:
                    # Only record non-empty rows that clearly attempted a URL/site name.
                    joined = " | ".join(v for v in str_vals if v)
                    if joined:
                        raw_rows.append({
                            "source_workbook": wb_path.name,
                            "source_sheet": sheet_name,
                            "source_row": r_idx,
                            "site_name": label_hint or joined[:60],
                            "original_url": "",
                            "normalized_url": "",
                            "existing_pattern": existing_pattern,
                            "row_keyword": row_keyword,
                            "inventory_status": "INVALID_OR_MISSING_URL",
                            "notes": "; ".join(notes_parts + [f"raw={joined[:100]}"]),
                        })
                    continue

                norm = normalize_url(original_url)
                raw_rows.append({
                    "source_workbook": wb_path.name,
                    "source_sheet": sheet_name,
                    "source_row": r_idx,
                    "site_name": _derive_site_name(norm or original_url, label_hint),
                    "original_url": original_url,
                    "normalized_url": norm,
                    "existing_pattern": existing_pattern,
                    "row_keyword": row_keyword,
                    "inventory_status": "ACTIVE" if norm else "INVALID_URL",
                    "notes": "; ".join(notes_parts),
                })

    return raw_rows
