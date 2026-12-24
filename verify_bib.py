#!/usr/bin/env python3
"""
verify_bib.py - Scan .bib and .md files for DOIs and verify them against
Crossref and OpenAlex.

Zero external dependencies (Python 3.9+ standard library only).
Emits GitHub Actions annotations (::error / ::warning) and a Markdown job
summary when running inside GitHub Actions, and works identically as a local CLI.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

# Matches standard Crossref/DataCite DOI syntax (10.<registrant>/<suffix>)
DOI_REGEX = re.compile(
    r"(?:https?://(?:dx\.)?doi\.org/|doi\s*[:=]\s*[\"{]?)?(10\.\d{4,9}/[^\s\"'{}<>\]\)]+)",
    re.IGNORECASE,
)
TRAILING_PUNCT = ".,;:)}\"'`"

CROSSREF_BASE = "https://api.crossref.org/works/"
OPENALEX_BASE = "https://api.openalex.org/works/https://doi.org/"

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".tox", "build", "dist"}


@dataclass
class DoiOccurrence:
    file: str
    line: int
    doi: str


@dataclass
class VerificationRecord:
    doi: str
    crossref_found: bool
    openalex_found: bool
    verified: bool
    is_retracted: bool
    title: str
    year: Optional[int]
    venue: str
    error: str
    occurrences: list[dict]


def str_to_bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def clean_doi(raw: str) -> str:
    cleaned = raw.strip()
    while cleaned and cleaned[-1] in TRAILING_PUNCT:
        if cleaned[-1] == ")" and cleaned.count("(") >= cleaned.count(")"):
            break
        cleaned = cleaned[:-1]
    return cleaned.strip()


def discover_files(raw_paths: list[str], extensions: set[str]) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()
    for raw in raw_paths:
        p = Path(raw)
        if not p.exists():
            continue
        if p.is_file():
            resolved = p.resolve()
            if resolved not in seen and (not extensions or p.suffix.lower() in extensions):
                seen.add(resolved)
                found.append(p)
        elif p.is_dir():
            for root, dirs, files in os.walk(p):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
                for fname in sorted(files):
                    fp = Path(root) / fname
                    if extensions and fp.suffix.lower() not in extensions:
                        continue
                    resolved = fp.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        found.append(fp)
    return found


def extract_dois_from_file(path: Path) -> list[DoiOccurrence]:
    occurrences: list[DoiOccurrence] = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return occurrences

    rel_path = path.as_posix()
    for line_no, line in enumerate(text.splitlines(), start=1):
        for match in DOI_REGEX.finditer(line):
            doi = clean_doi(match.group(1))
            if "/" in doi and len(doi) >= 10:
                occurrences.append(DoiOccurrence(file=rel_path, line=line_no, doi=doi))
    return occurrences


def fetch_json(url: str, user_agent: str, timeout: float = 15.0) -> tuple[Optional[dict], Optional[str]]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None, f"HTTP {resp.status}"
            return json.loads(resp.read().decode("utf-8")), None
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None, None
        return None, f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return None, str(exc)


def extract_crossref_year(msg: dict) -> Optional[int]:
    for key in ("published-print", "published-online", "issued", "created"):
        parts = msg.get(key, {}).get("date-parts")
        if parts and parts[0] and isinstance(parts[0][0], int):
            return parts[0][0]
    return None


def crossref_is_retracted(msg: dict) -> bool:
    for update in msg.get("update-to") or []:
        utype = str(update.get("type", "")).lower()
        if "retract" in utype:
            return True
    relation = msg.get("relation") or {}
    if "is-retracted-by" in relation:
        return True
    return False


def verify_doi(doi: str, user_agent: str, timeout: float = 15.0) -> tuple[bool, bool, bool, str, Optional[int], str, str]:
    encoded = urllib.parse.quote(doi, safe="")
    cr_data, cr_err = fetch_json(f"{CROSSREF_BASE}{encoded}", user_agent, timeout=timeout)
    oa_data, oa_err = fetch_json(f"{OPENALEX_BASE}{encoded}", user_agent, timeout=timeout)

    cr_msg = (cr_data or {}).get("message") if isinstance(cr_data, dict) else None
    cr_found = bool(cr_msg)
    oa_found = bool(oa_data and isinstance(oa_data, dict) and oa_data.get("id"))

    title = ""
    year: Optional[int] = None
    venue = ""
    retracted = False

    if cr_msg:
        titles = cr_msg.get("title") or []
        if titles:
            title = str(titles[0]).strip()
        year = extract_crossref_year(cr_msg)
        containers = cr_msg.get("container-title") or []
        if containers:
            venue = str(containers[0]).strip()
        if crossref_is_retracted(cr_msg):
            retracted = True

    if oa_found and oa_data:
        if not title and oa_data.get("title"):
            title = str(oa_data["title"]).strip()
        if year is None and isinstance(oa_data.get("publication_year"), int):
            year = oa_data["publication_year"]
        source = (oa_data.get("primary_location") or {}).get("source") or {}
        if not venue and source.get("display_name"):
            venue = str(source["display_name"]).strip()
        if oa_data.get("is_retracted") is True:
            retracted = True

    errors = []
    if cr_err:
        errors.append(f"Crossref: {cr_err}")
    if oa_err:
        errors.append(f"OpenAlex: {oa_err}")

    return cr_found, oa_found, retracted, title, year, venue, "; ".join(errors)


def emit_gh_annotation(level: str, file_path: str, line: int, message: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        safe_msg = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::{level} file={file_path},line={line}::{safe_msg}")


def write_github_outputs(total: int, verified: int, unverified: int, retracted: int) -> None:
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if not gh_out:
        return
    with open(gh_out, "a", encoding="utf-8") as fh:
        fh.write(f"total_dois={total}\n")
        fh.write(f"verified_dois={verified}\n")
        fh.write(f"unverified_dois={unverified}\n")
        fh.write(f"retracted_dois={retracted}\n")


def write_github_summary(records: list[VerificationRecord]) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    total = len(records)
    verified = sum(1 for r in records if r.verified and not r.is_retracted)
    unverified = sum(1 for r in records if not r.verified)
    retracted = sum(1 for r in records if r.is_retracted)

    lines = [
        "## Citation Verification Report",
        "",
        f"- **Unique DOIs checked:** {total}",
        f"- **Verified:** {verified}",
        f"- **Unresolved / potentially hallucinated:** {unverified}",
        f"- **Retracted:** {retracted}",
        "",
    ]
    if records:
        lines.extend(
            [
                "| Status | DOI | Year | Title | Locations |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for r in records:
            status = "RETRACTED" if r.is_retracted else ("VERIFIED" if r.verified else "UNRESOLVED")
            yr = str(r.year) if r.year is not None else "n.d."
            title = (r.title or "(not found)").replace("|", "\\|")
            locs = ", ".join(f"`{o['file']}:{o['line']}`" for o in r.occurrences[:3])
            if len(r.occurrences) > 3:
                locs += f" (+{len(r.occurrences) - 3} more)"
            lines.append(f"| {status} | `{r.doi}` | {yr} | {title} | {locs} |")
        lines.append("")

    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify DOIs in .bib and .md files against Crossref and OpenAlex."
    )
    parser.add_argument("--paths", default=".", help="Space-separated files or directories to scan.")
    parser.add_argument("--extensions", default=".bib,.md", help="Comma-separated extensions (e.g. .bib,.md).")
    parser.add_argument("--mailto", default="", help="Optional email for Crossref and OpenAlex polite pools.")
    parser.add_argument("--fail-on-retracted", default="true", help="Exit non-zero on retracted DOIs (true/false).")
    parser.add_argument("--fail-on-unverified", default="true", help="Exit non-zero on unresolved DOIs (true/false).")
    parser.add_argument("--delay", type=float, default=0.15, help="Delay between DOI lookups in seconds.")
    parser.add_argument("--timeout", type=float, default=15.0, help="HTTP timeout per request in seconds.")
    parser.add_argument("--report-json", default="", help="Optional output path for JSON report.")
    args = parser.parse_args(argv)

    raw_paths = [p for p in args.paths.split() if p.strip()]
    extensions = {
        (ext.strip().lower() if ext.strip().startswith(".") else f".{ext.strip().lower()}")
        for ext in args.extensions.split(",")
        if ext.strip()
    }
    fail_retracted = str_to_bool(args.fail_on_retracted)
    fail_unverified = str_to_bool(args.fail_on_unverified)

    files = discover_files(raw_paths, extensions)
    grouped: dict[str, list[DoiOccurrence]] = {}
    canonical_doi: dict[str, str] = {}

    for fp in files:
        for occ in extract_dois_from_file(fp):
            key = occ.doi.lower()
            canonical_doi.setdefault(key, occ.doi)
            grouped.setdefault(key, []).append(occ)

    if not grouped:
        print(f"Scanned {len(files)} file(s); no DOIs found.")
        write_github_outputs(0, 0, 0, 0)
        return 0

    contact = f" (mailto:{args.mailto.strip()})" if args.mailto.strip() else ""
    user_agent = f"verify-citations-action/1.0{contact}"

    records: list[VerificationRecord] = []
    keys = list(grouped.keys())
    for idx, key in enumerate(keys):
        doi = canonical_doi[key]
        occs = grouped[key]
        cr_found, oa_found, retracted, title, year, venue, err = verify_doi(
            doi, user_agent=user_agent, timeout=args.timeout
        )
        verified = cr_found or oa_found
        rec = VerificationRecord(
            doi=doi,
            crossref_found=cr_found,
            openalex_found=oa_found,
            verified=verified,
            is_retracted=retracted,
            title=title,
            year=year,
            venue=venue,
            error=err,
            occurrences=[{"file": o.file, "line": o.line} for o in occs],
        )
        records.append(rec)

        status = "RETRACTED" if retracted else ("VERIFIED" if verified else "UNRESOLVED")
        yr = str(year) if year is not None else "n.d."
        print(f"[{status}] {doi} | {yr} | {title or '(not found)'}")
        if err:
            print(f"    Warning: {err}")

        if not verified:
            for o in occs:
                emit_gh_annotation(
                    "error" if fail_unverified else "warning",
                    o.file,
                    o.line,
                    f"Unresolved or potentially hallucinated DOI: {doi} (not found in Crossref or OpenAlex).",
                )
        elif retracted:
            for o in occs:
                emit_gh_annotation(
                    "error" if fail_retracted else "warning",
                    o.file,
                    o.line,
                    f"Retracted publication detected for DOI: {doi} ({title}).",
                )

        if idx + 1 < len(keys) and args.delay > 0:
            time.sleep(args.delay)

    total = len(records)
    verified_count = sum(1 for r in records if r.verified and not r.is_retracted)
    unverified_count = sum(1 for r in records if not r.verified)
    retracted_count = sum(1 for r in records if r.is_retracted)

    write_github_outputs(total, verified_count, unverified_count, retracted_count)
    write_github_summary(records)

    if args.report_json.strip():
        out_path = Path(args.report_json.strip())
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps([asdict(r) for r in records], indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    print(
        f"\nSummary: checked={total}, verified={verified_count}, "
        f"unresolved={unverified_count}, retracted={retracted_count}"
    )

    if (fail_unverified and unverified_count > 0) or (fail_retracted and retracted_count > 0):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
