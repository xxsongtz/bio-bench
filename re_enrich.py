"""
re_enrich.py — Retroactive enrichment pass for existing scraped articles
========================================================================

For each article already in data/{bench}/metadata/{journal}/*.json:

  1. If the article has a PMCID but no data_availability:
       → Re-fetch full-text XML (EPMC first, then NCBI E-utilities fallback)
       → Parse Data Availability section
       → Update JSON, summary.csv, datasets.csv

  2. If the article has NO PMCID:
       → Search NCBI PMC by DOI (covers NIH-funded papers in NEJM/JAMA/Lancet
         that were deposited as author manuscripts)
       → If found, try JATS fetch + DA parse

  3. (Optional) --html-fallback flag:
       For articles still without data after steps 1-2, fetch the article's
       landing page HTML and extract Data Availability text + URLs.
       Useful for BMJ (mostly OA) and NEJM (shows DA panel publicly).

Outputs:
  • Updates JSON files in-place
  • Rewrites summary.csv and datasets.csv from the updated JSON files
  • Prints a before/after comparison

Usage:
  python re_enrich.py                         # both benches, no html fallback
  python re_enrich.py --bench clinical        # clinical only
  python re_enrich.py --html-fallback         # also try HTML scraping
  python re_enrich.py --journals nejm jama    # specific journals only
  python re_enrich.py --dry-run               # preview only, no file changes
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

import requests
from lxml import etree
from tqdm import tqdm

# Re-use helpers from scraper.py
import sys
sys.path.insert(0, str(Path(__file__).parent))

from scraper import (
    EPMC_BASE,
    NCBI_EFETCH,
    NCBI_ESEARCH,
    EPMC_PDF_TPL,
    DATASET_DOMAINS,
    NEGATIVE_PHRASES,
    Article,
    DatasetRef,
    fetch as scraper_fetch,
    fetch_jats,
    ncbi_lookup_pmcid,
    find_data_availability_node,
    text_of_node,
    extract_dataset_refs,
    has_negative_phrase,
    match_dataset_platform,
    safe_path_doi,
    SUMMARY_HEADER,
    DATASETS_HEADER,
    JOURNALS,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# HTML landing-page fallback (optional)
# ---------------------------------------------------------------------------

# Per-journal CSS/text selectors for data availability statements
# We look for known section headings and grab the following text block.
HTML_DA_PATTERNS = [
    r'(?:Data\s+(?:Availability|Sharing|Access)|Availability\s+of\s+[Dd]ata'
    r'|Code\s+Availability|Data\s+Statement)(?:\s+Statement)?'
    r'[^\n]{0,200}',
]
URL_PATTERN = re.compile(r'https?://[^\s)\]"\'<>{},]+')


def _scrape_html_da(session: requests.Session, url: str) -> tuple[str, list[str]]:
    """Fetch article HTML page and return (da_text, [urls]).
    Returns ('', []) on failure or if no DA section found."""
    try:
        r = session.get(url, timeout=30, headers={
            "User-Agent": "Mozilla/5.0 (compatible; BiostatsBench/1.0; research)"
        })
        if r.status_code != 200:
            return "", []
        html = r.text
        # Strip scripts/styles for cleaner text extraction
        html_clean = re.sub(r'<(?:script|style)[^>]*>.*?</(?:script|style)>',
                            '', html, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r'<[^>]+>', ' ', html_clean)
        text = re.sub(r'\s+', ' ', text)

        # Search for data availability heading + following text
        for pat in HTML_DA_PATTERNS:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                start = m.start()
                snippet = text[start:start + 800].strip()
                urls = [
                    u.rstrip('.,);>\"\'')
                    for u in URL_PATTERN.findall(snippet)
                    if match_dataset_platform(u)
                ]
                return snippet, urls
    except Exception as exc:
        logger.debug("HTML fallback error for %s: %s", url, exc)
    return "", []


# ---------------------------------------------------------------------------
# Core enrichment logic for one article
# ---------------------------------------------------------------------------

def enrich_article(
    session: requests.Session,
    art: dict,
    html_fallback: bool,
) -> dict:
    """Try to add data_availability + datasets to *art* (a JSON dict).

    Returns the (possibly updated) dict.  Never raises.
    """
    doi    = art.get("doi", "")
    pmcid  = art.get("pmcid", "")
    url    = art.get("url", "")

    already_has_da = bool(art.get("data_availability") or art.get("data_availability_snippet"))
    if already_has_da and art.get("has_data"):
        return art    # nothing to improve

    # ── Step 1: PMCID lookup if missing ─────────────────────────────────────
    if not pmcid:
        pmcid = ncbi_lookup_pmcid(session, doi)
        if pmcid:
            art["pmcid"] = pmcid
            art["pdf_url"] = EPMC_PDF_TPL.format(pmcid=pmcid)
            logger.debug("NCBI PMCID found for %s → %s", doi, pmcid)

    # ── Step 2: JATS XML fetch + parse ───────────────────────────────────────
    if pmcid and not (already_has_da and art.get("has_data")):
        xml_bytes = fetch_jats(session, pmcid)
        if xml_bytes:
            try:
                root = etree.fromstring(xml_bytes)
                da_node = find_data_availability_node(root)
                if da_node is not None:
                    da_text = text_of_node(da_node)
                    art["data_availability"] = da_text
                    art["data_availability_snippet"] = da_text[:200]
                    datasets = extract_dataset_refs(da_node, root)
                    if datasets:
                        art["datasets"] = [
                            {"url": d.url, "platform": d.platform, "context": d.context}
                            for d in datasets
                        ]
                        art["has_data"] = True
                        logger.debug("JATS enriched %s → %d datasets", doi, len(datasets))
            except Exception as exc:
                logger.debug("JATS parse error for %s: %s", doi, exc)

    # ── Step 3: HTML fallback ────────────────────────────────────────────────
    if html_fallback and not art.get("has_data") and url:
        time.sleep(1.0)   # be polite to publisher servers
        da_text, urls = _scrape_html_da(session, url)
        if da_text and not has_negative_phrase(da_text):
            if not art.get("data_availability"):
                art["data_availability"] = da_text
                art["data_availability_snippet"] = da_text[:200]
            if urls:
                existing = {d["url"] for d in art.get("datasets", [])}
                new_ds = []
                for u in urls:
                    if u not in existing:
                        platform = match_dataset_platform(u)
                        if platform:
                            new_ds.append({"url": u, "platform": platform, "context": da_text[:300]})
                            existing.add(u)
                if new_ds:
                    art.setdefault("datasets", []).extend(new_ds)
                    art["has_data"] = True
                    logger.debug("HTML fallback for %s → %d new datasets", doi, len(new_ds))

    return art


# ---------------------------------------------------------------------------
# CSV rewrite helpers
# ---------------------------------------------------------------------------

def rebuild_csvs(bench_root: Path) -> None:
    """Rebuild summary.csv and datasets.csv from all JSON files in metadata/."""
    meta_root = bench_root / "metadata"
    all_files = sorted(meta_root.rglob("*.json"))

    summary_path  = bench_root / "summary.csv"
    datasets_path = bench_root / "datasets.csv"

    with summary_path.open("w", encoding="utf-8", newline="") as sf, \
         datasets_path.open("w", encoding="utf-8", newline="") as df:

        sw = csv.writer(sf)
        dw = csv.writer(df)
        sw.writerow(SUMMARY_HEADER)
        dw.writerow(DATASETS_HEADER)

        for jf in all_files:
            try:
                art = json.loads(jf.read_text(encoding="utf-8"))
            except Exception:
                continue

            platforms = list({d["platform"] for d in art.get("datasets", [])})
            da_snippet = (art.get("data_availability") or "")[:200]

            sw.writerow([
                art.get("journal", ""),
                art.get("bench", ""),
                art.get("doi", ""),
                art.get("pmcid", ""),
                art.get("title", ""),
                "; ".join((art.get("authors") or [])[:5]),
                art.get("published", ""),
                art.get("url", ""),
                len(art.get("datasets", [])),
                art.get("has_data", False),
                "|".join(platforms),
                da_snippet,
            ])

            for ds in art.get("datasets", []):
                dw.writerow([
                    art.get("journal", ""),
                    art.get("bench", ""),
                    art.get("doi", ""),
                    art.get("pmcid", ""),
                    art.get("title", ""),
                    art.get("url", ""),
                    ds.get("url", ""),
                    ds.get("platform", ""),
                    ds.get("context", ""),
                ])

    logger.info("Rebuilt %s and %s from %d JSON files",
                summary_path.name, datasets_path.name, len(all_files))


# ---------------------------------------------------------------------------
# Main enrichment loop
# ---------------------------------------------------------------------------

def enrich_bench(
    *,
    bench: str,
    output_root: Path,
    html_fallback: bool,
    target_journals: Optional[list[str]],
    dry_run: bool,
    mailto: str,
) -> None:
    bench_root = output_root / bench
    meta_root  = bench_root / "metadata"

    if not meta_root.exists():
        logger.warning("No metadata dir for bench=%s, skipping", bench)
        return

    all_files = sorted(meta_root.rglob("*.json"))
    if target_journals:
        all_files = [
            f for f in all_files
            if f.parent.name in target_journals
        ]

    # Count before
    before_data = sum(
        1 for f in all_files
        if json.loads(f.read_text(encoding="utf-8")).get("has_data")
    )
    before_pmcid = sum(
        1 for f in all_files
        if json.loads(f.read_text(encoding="utf-8")).get("pmcid")
    )

    logger.info(
        "[%s] %d articles to check | before: pmcid=%d has_data=%d",
        bench, len(all_files), before_pmcid, before_data,
    )

    session = requests.Session()
    session.headers["User-Agent"] = "Biostatsbench-reenrich/1.0 (research)"

    updated = 0
    for jf in tqdm(all_files, desc=f"re_enrich:{bench}", unit="art"):
        art = json.loads(jf.read_text(encoding="utf-8"))
        orig_pmcid   = art.get("pmcid", "")
        orig_has_data = art.get("has_data", False)
        orig_da      = art.get("data_availability", "")

        art = enrich_article(session, art, html_fallback=html_fallback)
        time.sleep(0.2)

        changed = (
            art.get("pmcid", "") != orig_pmcid
            or art.get("has_data", False) != orig_has_data
            or art.get("data_availability", "") != orig_da
        )
        if changed:
            updated += 1
            if not dry_run:
                jf.write_text(
                    json.dumps(art, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

    logger.info("[%s] Updated %d / %d articles", bench, updated, len(all_files))

    if not dry_run:
        rebuild_csvs(bench_root)

    # Count after
    if not dry_run:
        all_files_check = sorted(meta_root.rglob("*.json"))
        after_data = sum(
            1 for f in all_files_check
            if json.loads(f.read_text(encoding="utf-8")).get("has_data")
        )
        after_pmcid = sum(
            1 for f in all_files_check
            if json.loads(f.read_text(encoding="utf-8")).get("pmcid")
        )
        print(f"\n[{bench}] Before → After")
        print(f"  PMCID  : {before_pmcid:4d} → {after_pmcid:4d}  (+{after_pmcid - before_pmcid})")
        print(f"  has_data: {before_data:4d} → {after_data:4d}  (+{after_data - before_data})")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> int:
    import os
    # load .env
    env_path = Path(__file__).parent / ".env"
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            if k.strip() and k.strip() not in os.environ:
                os.environ[k.strip()] = v.strip().strip('"').strip("'")

    parser = argparse.ArgumentParser(
        description="Re-enrich existing scraped articles with NCBI fallback + optional HTML scraping"
    )
    parser.add_argument("--bench", choices=["clinical", "genomics", "all"], default="all")
    parser.add_argument("--journals", nargs="+", default=None,
                        help="limit to these journal keys (e.g. nejm jama bmj)")
    parser.add_argument("--output", type=Path,
                        default=Path(__file__).parent / "data")
    parser.add_argument("--html-fallback", action="store_true",
                        help="also try scraping article HTML for DA sections")
    parser.add_argument("--dry-run", action="store_true",
                        help="print stats only, do not write any files")
    parser.add_argument("--mailto", default=os.environ.get("MAILTO", ""))
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    benches = ["clinical", "genomics"] if args.bench == "all" else [args.bench]
    for bench in benches:
        enrich_bench(
            bench=bench,
            output_root=args.output,
            html_fallback=args.html_fallback,
            target_journals=args.journals,
            dry_run=args.dry_run,
            mailto=args.mailto,
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
