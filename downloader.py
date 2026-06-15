"""
Biostats Bench Downloader
=========================

Downloads two types of assets for each article already collected by scraper.py:

  1. Open-Access PDFs
     ─ Looks up each DOI via Unpaywall (https://unpaywall.org/api/v2)
     ─ Downloads the best OA PDF found (prefers published version over preprint)
     ─ Falls back to Europe PMC PDF for articles with a PMCID

  2. Datasets (publicly accessible only)
     Platform       Method
     ─────────────  ────────────────────────────────────────
     GitHub         ZIP archive of default branch via GitHub API
     GitLab         ZIP archive of default branch
     Zenodo         All files listed by Zenodo REST API
     Dryad          All files listed by Dryad REST API
     OSF             All files listed by OSF REST API
     Figshare       All files listed by Figshare API
     GigaDB         Direct ZIP download
     ─────────────  ────────────────────────────────────────
     Skipped (controlled / too large):
       EGA, dbGaP, UK Biobank, NCBI SRA, NCBI GEO, ENA,
       ArrayExpress, PRIDE, ICPSR, PhysioNet, Synapse, …

Output layout:
  data/{bench}/pdfs/{journal}/{doi_safe}.pdf
  data/{bench}/datasets/{doi_safe}/{filename}
  data/{bench}/download_log.csv    ← per-asset status (resume-safe)

Usage:
  pip install -r requirements.txt
  python downloader.py --mailto you@example.com
  python downloader.py --bench clinical --mailto you@example.com
  python downloader.py --skip-pdfs                          # datasets only
  python downloader.py --skip-datasets                      # PDFs only
  python downloader.py --journals aje ije --mailto you@example.com

Environment variables (optional, can also be set in .env):
  GITHUB_TOKEN  — personal access token (scope: public_repo)
                  raises GitHub API rate limit from 60 → 5 000 req/hour
  MAILTO        — fallback if --mailto is not supplied on the CLI
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse, quote

import requests
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)
from tqdm import tqdm

# ---------------------------------------------------------------------------
# Load .env (if present) before reading env vars
# ---------------------------------------------------------------------------

def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    with path.open() as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:   # env var already set wins
                os.environ[key] = val

_load_dotenv(Path(__file__).parent / ".env")

# ---------------------------------------------------------------------------
# Config / constants
# ---------------------------------------------------------------------------

logger = logging.getLogger(__name__)

UNPAYWALL_API = "https://api.unpaywall.org/v2/{doi}?email={email}"
EPMC_PDF_TPL  = "https://europepmc.org/articles/{pmcid}?pdf=render"

# Platforms we download vs. skip
DOWNLOADABLE_PLATFORMS = {
    "GitHub", "GitLab", "Zenodo", "Dryad", "OSF",
    "Figshare", "GigaDB", "Mendeley Data",
}
SKIP_PLATFORMS = {
    "EGA", "dbGaP", "UK Biobank", "NCBI SRA", "NCBI GEO", "ENA",
    "ArrayExpress", "PRIDE", "ICPSR", "openICPSR", "PhysioNet", "Synapse",
    "cBioPortal", "GWAS Catalog", "PDB", "DDBJ", "NCBI FTP",
    "HCP", "ImmPort", "IHME", "Our World In Data", "Kaggle",
    "Harvard Dataverse", "Dataverse", "ClinicalTrials.gov",
    "healthdata.gov",
}

LOG_HEADER = [
    "bench", "journal", "doi", "asset_type",
    "asset_url", "local_path", "status", "error",
]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def doi_to_safe(doi: str) -> str:
    """Convert a DOI to a filesystem-safe string."""
    return re.sub(r'[^\w\-]', '_', doi)


def make_session(github_token: str = "") -> requests.Session:
    session = requests.Session()
    session.headers["User-Agent"] = "Biostatsbench/1.0 (research)"
    if github_token:
        session.headers["Authorization"] = f"token {github_token}"
    return session


@retry(
    retry=retry_if_exception_type(requests.exceptions.RequestException),
    wait=wait_exponential(multiplier=1, min=2, max=30),
    stop=stop_after_attempt(4),
    reraise=True,
)
def _get(session: requests.Session, url: str, **kwargs) -> requests.Response:
    resp = session.get(url, timeout=60, **kwargs)
    if resp.status_code == 429:
        retry_after = int(resp.headers.get("Retry-After", "30"))
        logger.warning("Rate-limited; sleeping %ds", retry_after)
        time.sleep(retry_after)
        raise requests.exceptions.ConnectionError("rate-limited")
    return resp


def _stream_download(session: requests.Session, url: str, dest: Path) -> bool:
    """Download *url* to *dest*. Returns True on success."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with session.get(url, stream=True, timeout=120) as r:
            r.raise_for_status()
            # Check content-type — skip HTML error pages
            ct = r.headers.get("Content-Type", "")
            if "text/html" in ct and dest.suffix == ".pdf":
                logger.debug("Skipping HTML response for PDF: %s", url)
                return False
            with dest.open("wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    f.write(chunk)
        if dest.stat().st_size < 512:
            dest.unlink(missing_ok=True)
            return False
        return True
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise exc


# ---------------------------------------------------------------------------
# Download log (append-only CSV, resume-safe)
# ---------------------------------------------------------------------------

class DownloadLog:
    def __init__(self, path: Path):
        self.path = path
        self._seen: set[tuple] = set()   # (doi, asset_type, asset_url)
        if path.exists():
            with path.open() as f:
                for row in csv.DictReader(f):
                    self._seen.add((row["doi"], row["asset_type"], row["asset_url"]))
        self._file = path.open("a", encoding="utf-8", newline="")
        self._writer = csv.writer(self._file)
        if not path.exists() or path.stat().st_size == 0:
            self._writer.writerow(LOG_HEADER)
            self._file.flush()

    def already_done(self, doi: str, asset_type: str, asset_url: str) -> bool:
        return (doi, asset_type, asset_url) in self._seen

    def record(
        self,
        bench: str,
        journal: str,
        doi: str,
        asset_type: str,
        asset_url: str,
        local_path: str,
        status: str,
        error: str = "",
    ) -> None:
        self._writer.writerow([
            bench, journal, doi, asset_type,
            asset_url, local_path, status, error,
        ])
        self._file.flush()
        self._seen.add((doi, asset_type, asset_url))

    def close(self):
        self._file.close()


# ---------------------------------------------------------------------------
# PDF downloader (Unpaywall → Europe PMC fallback)
# ---------------------------------------------------------------------------

def get_oa_pdf_url(session: requests.Session, doi: str, mailto: str) -> Optional[str]:
    """Return the best OA PDF URL from Unpaywall, or None."""
    url = UNPAYWALL_API.format(doi=quote(doi, safe=""), email=quote(mailto))
    try:
        r = _get(session, url)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        data = r.json()
        best = data.get("best_oa_location") or {}
        pdf = best.get("url_for_pdf") or best.get("url")
        if pdf:
            return pdf
        # Fallback: iterate all locations
        for loc in data.get("oa_locations", []):
            pdf = loc.get("url_for_pdf") or loc.get("url")
            if pdf and ".pdf" in pdf.lower():
                return pdf
    except Exception as exc:
        logger.debug("Unpaywall error for %s: %s", doi, exc)
    return None


def download_pdf(
    session: requests.Session,
    article: dict,
    output_root: Path,
    mailto: str,
    log: DownloadLog,
) -> None:
    doi    = article["doi"]
    pmcid  = article.get("pmcid", "")
    bench  = article["bench"]
    journal = article["journal"]
    doi_safe = doi_to_safe(doi)

    dest = output_root / bench / "pdfs" / journal / f"{doi_safe}.pdf"

    # Skip if already downloaded
    if dest.exists() and dest.stat().st_size > 512:
        return

    # ── 1. Unpaywall ────────────────────────────────────────────────────────
    pdf_url = get_oa_pdf_url(session, doi, mailto)
    time.sleep(0.12)   # ~8 req/s polite

    # ── 2. Europe PMC fallback ───────────────────────────────────────────────
    if not pdf_url and pmcid:
        pdf_url = EPMC_PDF_TPL.format(pmcid=pmcid)

    if not pdf_url:
        log.record(bench, journal, doi, "pdf", "", "", "no_oa_url")
        return

    try:
        ok = _stream_download(session, pdf_url, dest)
        if ok:
            log.record(bench, journal, doi, "pdf", pdf_url,
                       str(dest.relative_to(output_root)), "ok")
            logger.debug("  PDF ✓  %s", doi)
        else:
            log.record(bench, journal, doi, "pdf", pdf_url, "", "empty_response")
    except Exception as exc:
        log.record(bench, journal, doi, "pdf", pdf_url, "", "error", str(exc))
        logger.warning("  PDF ✗  %s  %s", doi, exc)


# ---------------------------------------------------------------------------
# Dataset downloaders — one function per platform
# ---------------------------------------------------------------------------

def _github_zip_url(repo_url: str, session: requests.Session) -> Optional[str]:
    """Return zipball URL for the default branch of a GitHub repo."""
    m = re.match(r'https?://github\.com/([^/]+/[^/\s#?]+)', repo_url)
    if not m:
        return None
    slug = m.group(1).rstrip("/")
    api_url = f"https://api.github.com/repos/{slug}"
    try:
        r = _get(session, api_url)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        branch = r.json().get("default_branch", "main")
        return f"https://github.com/{slug}/archive/refs/heads/{branch}.zip"
    except Exception as exc:
        logger.debug("GitHub API error for %s: %s", repo_url, exc)
        # Try common branches directly
        return f"https://github.com/{slug}/archive/refs/heads/main.zip"


def _gitlab_zip_url(repo_url: str) -> Optional[str]:
    m = re.match(r'https?://gitlab\.com/([^/]+/[^/\s#?]+)', repo_url)
    if not m:
        return None
    slug = m.group(1).rstrip("/")
    return f"https://gitlab.com/{slug}/-/archive/main/{slug.replace('/', '-')}-main.zip"


def _zenodo_files(record_url: str, session: requests.Session) -> list[tuple[str, str]]:
    """Return [(filename, download_url)] for a Zenodo record."""
    # Extract record ID from URL like:
    #   https://zenodo.org/record/1234567
    #   https://zenodo.org/records/1234567
    #   https://doi.org/10.5281/zenodo.1234567
    record_id = None
    m = re.search(r'zenodo\.org/(?:record|records)/(\d+)', record_url)
    if m:
        record_id = m.group(1)
    else:
        m = re.search(r'10\.5281/zenodo\.(\d+)', record_url)
        if m:
            record_id = m.group(1)
    if not record_id:
        return []
    try:
        api = f"https://zenodo.org/api/records/{record_id}"
        r = _get(session, api)
        r.raise_for_status()
        files = r.json().get("files", [])
        return [(f["key"], f["links"]["self"]) for f in files]
    except Exception as exc:
        logger.debug("Zenodo API error for %s: %s", record_url, exc)
        return []


def _dryad_files(record_url: str, session: requests.Session) -> list[tuple[str, str]]:
    """Return [(filename, download_url)] for a Dryad dataset."""
    # Dryad DOI pattern: doi:10.5061/dryad.XXXXX or https://doi.org/10.5061/dryad.XXXXX
    m = re.search(r'(10\.5061/dryad\.[^\s/?#&]+)', record_url)
    if not m:
        return []
    doi_path = m.group(1)
    try:
        api = f"https://datadryad.org/api/v2/datasets/doi%3A{quote(doi_path, safe='')}"
        r = _get(session, api)
        r.raise_for_status()
        data = r.json()
        version_id = data.get("_links", {}).get("stash:version", {}).get("href", "")
        if not version_id:
            return []
        files_url = f"https://datadryad.org{version_id}/files"
        r2 = _get(session, files_url)
        r2.raise_for_status()
        files = r2.json().get("_embedded", {}).get("stash:files", [])
        result = []
        for f in files:
            fname = f.get("path", "unknown")
            dl_link = f.get("_links", {}).get("stash:file-download", {}).get("href", "")
            if dl_link:
                result.append((fname, f"https://datadryad.org{dl_link}"))
        return result
    except Exception as exc:
        logger.debug("Dryad API error for %s: %s", record_url, exc)
        return []


def _osf_files(record_url: str, session: requests.Session) -> list[tuple[str, str]]:
    """Return [(filename, download_url)] for an OSF project/component."""
    m = re.search(r'osf\.io/([a-z0-9]+)', record_url, re.IGNORECASE)
    if not m:
        return []
    node_id = m.group(1)
    try:
        api = f"https://api.osf.io/v2/nodes/{node_id}/files/osfstorage/?format=json"
        r = _get(session, api)
        if r.status_code == 404:
            # Might be a file link directly
            return []
        r.raise_for_status()
        items = r.json().get("data", [])
        result = []
        for item in items:
            attr = item.get("attributes", {})
            if attr.get("kind") == "file":
                name = attr.get("name", "unknown")
                dl = item.get("links", {}).get("download", "")
                if dl:
                    result.append((name, dl))
        return result
    except Exception as exc:
        logger.debug("OSF API error for %s: %s", record_url, exc)
        return []


def download_dataset(
    session: requests.Session,
    ds: dict,
    output_root: Path,
    log: DownloadLog,
) -> None:
    doi      = ds["doi"]
    bench    = ds["bench"]
    journal  = ds["journal"]
    platform = ds["dataset_platform"]
    ds_url   = ds["dataset_url"]
    doi_safe = doi_to_safe(doi)

    if platform not in DOWNLOADABLE_PLATFORMS:
        return   # silently skip controlled-access repos
    if log.already_done(doi, f"dataset:{platform}", ds_url):
        return

    dest_dir = output_root / bench / "datasets" / doi_safe
    dest_dir.mkdir(parents=True, exist_ok=True)

    files_to_download: list[tuple[str, str]] = []   # (local_filename, url)

    try:
        if platform == "GitHub":
            zip_url = _github_zip_url(ds_url, session)
            time.sleep(0.5)   # respect GitHub API limit
            if zip_url:
                repo_name = re.sub(r'[^\w\-]', '_', ds_url.rstrip("/").split("/")[-1])
                files_to_download = [(f"{repo_name}.zip", zip_url)]

        elif platform == "GitLab":
            zip_url = _gitlab_zip_url(ds_url)
            if zip_url:
                repo_name = re.sub(r'[^\w\-]', '_', ds_url.rstrip("/").split("/")[-1])
                files_to_download = [(f"{repo_name}.zip", zip_url)]

        elif platform == "Zenodo":
            files_to_download = [
                (fname, url) for fname, url in _zenodo_files(ds_url, session)
            ]
            time.sleep(0.3)

        elif platform == "Dryad":
            files_to_download = [
                (fname, url) for fname, url in _dryad_files(ds_url, session)
            ]
            time.sleep(0.5)

        elif platform == "OSF":
            files_to_download = [
                (fname, url) for fname, url in _osf_files(ds_url, session)
            ]
            time.sleep(0.3)

        elif platform in ("Figshare", "Mendeley Data", "GigaDB"):
            # Best-effort: direct download or note the URL
            filename = ds_url.rstrip("/").split("/")[-1] or "dataset"
            if "." not in filename:
                filename += ".zip"
            files_to_download = [(filename, ds_url)]

    except Exception as exc:
        log.record(bench, journal, doi, f"dataset:{platform}",
                   ds_url, "", "api_error", str(exc))
        logger.warning("  DS-API ✗  %s  %s  %s", platform, doi, exc)
        return

    if not files_to_download:
        log.record(bench, journal, doi, f"dataset:{platform}",
                   ds_url, "", "no_files_found")
        return

    all_ok = True
    for fname, file_url in files_to_download:
        # Sanitise filename
        safe_fname = re.sub(r'[^\w\-.]', '_', fname)[-200:]
        dest = dest_dir / safe_fname
        if dest.exists() and dest.stat().st_size > 0:
            continue
        try:
            ok = _stream_download(session, file_url, dest)
            if not ok:
                all_ok = False
                logger.warning("  DS ✗  empty  %s", file_url)
            else:
                logger.debug("  DS ✓  %s", safe_fname)
        except Exception as exc:
            all_ok = False
            logger.warning("  DS ✗  %s  %s  %s", platform, safe_fname, exc)

    status = "ok" if all_ok else "partial"
    log.record(
        bench, journal, doi, f"dataset:{platform}",
        ds_url,
        str(dest_dir.relative_to(output_root)),
        status,
    )


# ---------------------------------------------------------------------------
# Per-bench runner
# ---------------------------------------------------------------------------

def run_bench(
    *,
    bench: str,
    output_root: Path,
    mailto: str,
    skip_pdfs: bool,
    skip_datasets: bool,
    target_journals: Optional[list[str]],
    github_token: str,
) -> None:
    bench_root  = output_root / bench
    summary_csv = bench_root / "summary.csv"
    datasets_csv = bench_root / "datasets.csv"

    if not summary_csv.exists():
        logger.warning("No summary.csv found for bench=%s — skipping", bench)
        return

    session = make_session(github_token)
    log = DownloadLog(bench_root / "download_log.csv")

    # ── PDFs ────────────────────────────────────────────────────────────────
    if not skip_pdfs:
        with summary_csv.open() as f:
            articles = list(csv.DictReader(f))

        if target_journals:
            articles = [a for a in articles if a["journal"] in target_journals]

        logger.info("[%s] Downloading PDFs for %d articles …", bench, len(articles))
        for art in tqdm(articles, desc=f"{bench}-pdfs", unit="art"):
            if log.already_done(art["doi"], "pdf", ""):
                continue
            download_pdf(session, art, output_root, mailto, log)

    # ── Datasets ────────────────────────────────────────────────────────────
    if not skip_datasets and datasets_csv.exists():
        with datasets_csv.open() as f:
            ds_rows = list(csv.DictReader(f))

        if target_journals:
            ds_rows = [d for d in ds_rows if d["journal"] in target_journals]

        downloadable = [d for d in ds_rows if d["dataset_platform"] in DOWNLOADABLE_PLATFORMS]
        skipped_count = len(ds_rows) - len(downloadable)
        if skipped_count:
            logger.info(
                "[%s] Skipping %d controlled/large-scale datasets (EGA, GEO, SRA, …)",
                bench, skipped_count,
            )

        logger.info("[%s] Downloading %d datasets …", bench, len(downloadable))
        for ds in tqdm(downloadable, desc=f"{bench}-datasets", unit="ds"):
            download_dataset(session, ds, output_root, log)

    log.close()

    # ── Summary ─────────────────────────────────────────────────────────────
    if (bench_root / "download_log.csv").exists():
        with (bench_root / "download_log.csv").open() as f:
            log_rows = list(csv.DictReader(f))
        ok_pdfs = sum(1 for r in log_rows if r["asset_type"] == "pdf" and r["status"] == "ok")
        ok_ds   = sum(1 for r in log_rows if r["asset_type"].startswith("dataset") and r["status"] in ("ok", "partial"))
        logger.info("[%s] PDFs downloaded: %d  |  Datasets downloaded: %d", bench, ok_pdfs, ok_ds)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Biostats Bench Downloader — PDFs and datasets"
    )
    parser.add_argument(
        "--bench",
        choices=["clinical", "genomics", "all"],
        default="all",
    )
    parser.add_argument(
        "--journals",
        nargs="+",
        default=None,
        help="filter to specific journal keys (e.g. aje ije nat_genetics)",
    )
    parser.add_argument(
        "--mailto",
        default=os.environ.get("MAILTO", ""),
        help="contact email for Unpaywall (required for PDF download)",
    )
    parser.add_argument(
        "--github-token",
        default=os.environ.get("GITHUB_TOKEN", ""),
        help="GitHub PAT (raises rate limit 60→5000 req/hr). "
             "Falls back to GITHUB_TOKEN env var.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).parent / "data",
    )
    parser.add_argument("--skip-pdfs",     action="store_true")
    parser.add_argument("--skip-datasets", action="store_true")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    if not args.skip_pdfs and not args.mailto:
        logger.error(
            "PDF download requires --mailto (used for the Unpaywall API). "
            "Pass --skip-pdfs to skip PDF download, or set MAILTO in .env"
        )
        return 1

    if args.github_token:
        logger.info("GitHub token loaded — using authenticated API (5000 req/hr)")
    else:
        logger.warning("No GitHub token — anonymous GitHub API (60 req/hr). "
                       "Set GITHUB_TOKEN in .env to avoid rate limits.")

    benches = ["clinical", "genomics"] if args.bench == "all" else [args.bench]

    for bench in benches:
        run_bench(
            bench=bench,
            output_root=args.output,
            mailto=args.mailto,
            skip_pdfs=args.skip_pdfs,
            skip_datasets=args.skip_datasets,
            target_journals=args.journals,
            github_token=args.github_token,
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
