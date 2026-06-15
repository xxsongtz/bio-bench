"""
Biostats Bench Scraper — Bench-Clinical & Bench-Genomics
=========================================================

Strategy (mirrors pnas_scraper design):
  1. Discovery via OpenAlex (api.openalex.org)
       Filter by journal ISSN.  Optional date range (--from-date / --to-date).
       No concept filter — the journal itself defines the scope.

  2. Full text + Data Availability via Europe PMC (ebi.ac.uk/europepmc)
       For every article that has a PMCID in PMC's full-text store,
       we fetch JATS XML, locate the Data Availability section,
       extract dataset URLs (Dryad / OSF / Zenodo / GitHub / GigaDB / …).

  3. Articles without a PMC full-text record are still written to summary.csv
       with has_data=False.  Only confirmed dataset links go to datasets.csv.

Output layout (identical convention to pnas_scraper):
  data/
    summary.csv                   — one row per article
    datasets.csv                  — one row per dataset link
    metadata/{bench}/{journal}/   — per-article JSON

Journals covered
  Bench-Clinical:
    NEJM, The Lancet, JAMA, BMJ, AJE, IJE, Annals of Internal Medicine
  Bench-Genomics:
    Nature Genetics, Genome Biology, GigaScience, AJHG,
    Genome Research, PLOS Genetics

Usage:
  pip install -r requirements.txt
  python scraper.py --mailto you@example.com
  python scraper.py --bench clinical --from-date 2022-01-01 --to-date 2023-12-31
  python scraper.py --journals aje ije --per-journal 50 --mailto you@example.com
  python scraper.py --bench genomics --from-date 2023-01-01 --per-journal 0   # unlimited
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import random
import re
import sys
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Iterator, Optional

import requests
from lxml import etree
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)
from tqdm import tqdm

# ---------------------------------------------------------------------------
# Journal registry
# ---------------------------------------------------------------------------

JOURNALS: dict[str, dict] = {
    # ── Bench-Clinical ──────────────────────────────────────────────────────
    "nejm": {
        "label": "NEJM",
        "bench": "clinical",
        "issns": ["0028-4793", "1533-4406"],
        "url_template": "https://www.nejm.org/doi/{doi}",
    },
    "lancet": {
        "label": "The Lancet",
        "bench": "clinical",
        "issns": ["0140-6736", "1474-547X"],
        "url_template": "https://www.thelancet.com/journals/lancet/article/doi/{doi}/fulltext",
    },
    "jama": {
        "label": "JAMA",
        "bench": "clinical",
        "issns": ["0098-7484", "1538-3598"],
        "url_template": "https://jamanetwork.com/journals/jama/fullarticle/{doi}",
    },
    "bmj": {
        "label": "BMJ",
        "bench": "clinical",
        "issns": ["1756-1833", "0959-8138", "1468-5833"],
        "url_template": "https://www.bmj.com/lookup/doi/{doi}",
    },
    "aje": {
        "label": "AJE",
        "bench": "clinical",
        "issns": ["0002-9262", "1476-6256"],
        "url_template": "https://academic.oup.com/aje/article-lookup/doi/{doi}",
    },
    "ije": {
        "label": "IJE",
        "bench": "clinical",
        "issns": ["0300-5771", "1464-3685"],
        "url_template": "https://academic.oup.com/ije/article-lookup/doi/{doi}",
    },
    "annals": {
        "label": "Annals of Internal Medicine",
        "bench": "clinical",
        "issns": ["0003-4819", "1539-3704"],
        "url_template": "https://www.acpjournals.org/doi/{doi}",
    },
    # ── Bench-Genomics ───────────────────────────────────────────────────────
    "nat_genetics": {
        "label": "Nature Genetics",
        "bench": "genomics",
        "issns": ["1061-4036", "1546-1718"],
        "url_template": "https://www.nature.com/articles/{doi}",
    },
    "genome_biology": {
        "label": "Genome Biology",
        "bench": "genomics",
        "issns": ["1474-7596", "1474-760X"],
        "url_template": "https://genomebiology.biomedcentral.com/articles/{doi}",
    },
    "gigascience": {
        "label": "GigaScience",
        "bench": "genomics",
        "issns": ["2047-217X"],
        "url_template": "https://academic.oup.com/gigascience/article-lookup/doi/{doi}",
    },
    "ajhg": {
        "label": "AJHG",
        "bench": "genomics",
        "issns": ["0002-9297", "1537-6605"],
        "url_template": "https://www.cell.com/ajhg/fulltext/{doi}",
    },
    "genome_research": {
        "label": "Genome Research",
        "bench": "genomics",
        "issns": ["1088-9051", "1549-5469"],
        "url_template": "https://genome.cshlp.org/content/{doi}",
    },
    "plos_genetics": {
        "label": "PLOS Genetics",
        "bench": "genomics",
        "issns": ["1553-7390", "1553-7404"],
        "url_template": "https://journals.plos.org/plosgenetics/article?id={doi}",
    },
}

# Dataset hosting platforms we recognize (url-substring → label)
DATASET_DOMAINS: dict[str, str] = {
    "datadryad.org": "Dryad",
    "doi.org/10.5061/dryad": "Dryad",
    "osf.io": "OSF",
    "figshare.com": "Figshare",
    "zenodo.org": "Zenodo",
    "github.com": "GitHub",
    "gitlab.com": "GitLab",
    "bitbucket.org": "Bitbucket",
    "dataverse.harvard.edu": "Harvard Dataverse",
    "dataverse.org": "Dataverse",
    "icpsr.umich.edu": "ICPSR",
    "openicpsr.org": "openICPSR",
    "ncbi.nlm.nih.gov/geo": "NCBI GEO",
    "ncbi.nlm.nih.gov/sra": "NCBI SRA",
    "ncbi.nlm.nih.gov/dbvar": "dbVar",
    "ebi.ac.uk/arrayexpress": "ArrayExpress",
    "ebi.ac.uk/ena": "ENA",
    "ebi.ac.uk/pride": "PRIDE",
    "ddbj.nig.ac.jp": "DDBJ",
    "data.mendeley.com": "Mendeley Data",
    "mendeley.com/datasets": "Mendeley Data",
    "physionet.org": "PhysioNet",
    "kaggle.com": "Kaggle",
    "rcsb.org": "PDB",
    "gigadb.org": "GigaDB",
    "ftp.ncbi.nlm.nih.gov": "NCBI FTP",
    "dbgap": "dbGaP",
    "ukbiobank.ac.uk": "UK Biobank",
    "synapse.org": "Synapse",
    "cbioportal.org": "cBioPortal",
    "ebi.ac.uk/gwas": "GWAS Catalog",
    "humanconnectome.org": "HCP",
    "immport.org": "ImmPort",
    "ega-archive.org": "EGA",
    "clinicaltrials.gov": "ClinicalTrials.gov",
    "ourworldindata.org": "Our World In Data",
    "healthdata.gov": "healthdata.gov",
    "code.ihme.washington.edu": "IHME",
    # Government & public health data portals
    "data.cdc.gov": "CDC Data",
    "atsdr.cdc.gov": "CDC ATSDR",
    "cdc.gov/nchs": "NCHS",
    "wonder.cdc.gov": "CDC WONDER",
    "census.gov": "US Census",
    "data.gov": "Data.gov",
    "bls.gov": "BLS",
    "hhs.gov": "HHS",
    "cms.gov": "CMS",
    "medicare.gov/data": "Medicare Data",
    "ahrq.gov": "AHRQ",
    "data.europa.eu": "EU Open Data",
    "ukdataservice.ac.uk": "UK Data Service",
    "gesis.org": "GESIS",
    "abs.gov.au": "ABS",
    "statistics.gov.scot": "Scottish Statistics",
    # Clinical & biomedical repositories
    "vivli.org": "Vivli",
    "nda.nih.gov": "NIMH Data Archive",
    "dar.nimh.nih.gov": "NIMH DAR",
    "niagads.org": "NIAGADS",
    "iDASH": "iDASH",
    "data.world": "data.world",
    "re3data.org": "re3data",
    "pangaea.de": "PANGAEA",
    "lincs.hms.harvard.edu": "LINCS",
    "g-node.org": "G-Node",
    "brainlife.io": "brainlife.io",
    "protocols.io": "protocols.io",
    "cghub.ucsc.edu": "CGHub",
    "tcga": "TCGA",
    "gdc.cancer.gov": "GDC",
    "portal.gdc.cancer.gov": "GDC",
    "cancer.gov/ccg": "NCI CCG",
    "gtexportal.org": "GTEx",
    "encode-project.org": "ENCODE",
    "encodeproject.org": "ENCODE",
    # Dataverse instances & DOI prefixes for repositories
    "borealisdata.ca": "Borealis",
    "doi.org/10.5683": "Borealis",          # Borealis/Scholars Portal DOI prefix
    "doi.org/10.7910": "Harvard Dataverse",  # Harvard Dataverse DOI prefix
    "doi.org/10.5281": "Zenodo",             # Zenodo DOI prefix
    "doi.org/10.6084": "Figshare",           # Figshare DOI prefix
    "doi.org/10.17605": "OSF",               # OSF DOI prefix
    "doi.org/10.3886": "ICPSR",              # ICPSR DOI prefix
    "doi.org/10.25380": "UK Data Service",   # UK Data Service DOI prefix
    "dataverse.nl": "DANS Dataverse",
    "dans.knaw.nl": "DANS",
    # Additional clinical & epidemiology data portals
    "data.icmr.org.in": "ICMR Data",
    "registry.opendata.aws": "AWS Open Data",
    "portal.dementiasplatform.uk": "Dementias Platform UK",
    "g2aging.org": "Gateway to Global Aging",
    "nurseshealthstudy.org": "Nurses Health Study",
    "alspac.bris.ac.uk": "ALSPAC",
    "share.iarc.fr": "IARC",
    "sites.cscc.unc.edu/aric": "ARIC",
    "biologic.nih.gov": "BioLINCC",
    "biolincc.nhlbi.nih.gov": "BioLINCC",
    "sleepdata.org": "NSRR",
    "www.ohri.ca": "Ottawa Hospital Research",
    "connect.icpsr.umich.edu": "ICPSR",
    "mortality.org": "HMD",
    "www.mortality.org": "HMD",
    "humanmortality.de": "HMD",
    "ihis.ipums.org": "IPUMS",
    "ipums.org": "IPUMS",
    "usa.ipums.org": "IPUMS",
    "nhanes.cdc.gov": "NHANES",
    "seer.cancer.gov": "SEER",
    "surveillance.cancer.gov": "NCI Surveillance",
}

NEGATIVE_PHRASES = [
    "available upon request",
    "available on request",
    "from the corresponding author",
    "not publicly available",
    "restricted access",
    "data are not available",
    "data not available",
    "not available",
    "upon reasonable request",
]

OPENALEX_BASE = "https://api.openalex.org"
EPMC_BASE     = "https://www.ebi.ac.uk/europepmc/webservices/rest"
EPMC_PDF_TPL  = "https://europepmc.org/articles/{pmcid}?pdf=render"
NCBI_EFETCH   = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
NCBI_ESEARCH  = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"

REQUEST_TIMEOUT = 30
MIN_DELAY = 0.5
MAX_DELAY = 1.5

logger = logging.getLogger("biostats_scraper")


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class DatasetRef:
    url: str
    platform: str
    context: str  # short excerpt around the URL


@dataclass
class Article:
    journal: str          # key from JOURNALS dict (e.g. "nejm")
    bench: str            # "clinical" | "genomics"
    title: str
    doi: str
    openalex_id: str
    pmcid: str            # empty string if not in PMC
    url: str
    authors: list[str] = field(default_factory=list)
    published: str = ""
    abstract: str = ""
    data_availability: str = ""
    datasets: list[DatasetRef] = field(default_factory=list)
    has_data: bool = False   # True if ≥1 public dataset link found
    pdf_url: str = ""


# ---------------------------------------------------------------------------
# HTTP utilities
# ---------------------------------------------------------------------------

def make_session(mailto: str) -> requests.Session:
    s = requests.Session()
    ua = f"biostats-bench-scraper/1.0 (mailto:{mailto})" if mailto else "biostats-bench-scraper/1.0"
    s.headers.update({
        "User-Agent": ua,
        "Accept": "application/json, application/xml, text/xml;q=0.9, */*;q=0.5",
        "Accept-Language": "en-US,en;q=0.9",
    })
    return s


class RetryableHTTPError(Exception):
    pass


@retry(
    reraise=True,
    stop=stop_after_attempt(4),
    wait=wait_exponential(multiplier=2, min=2, max=20),
    retry=retry_if_exception_type((
        RetryableHTTPError,
        requests.ConnectionError,
        requests.Timeout,
        requests.exceptions.SSLError,
        requests.exceptions.ChunkedEncodingError,
    )),
)
def fetch(session: requests.Session, url: str, *,
          params: dict | None = None,
          stream: bool = False,
          accept: str | None = None) -> requests.Response:
    time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
    headers = {}
    if accept:
        headers["Accept"] = accept
    resp = session.get(url, params=params, headers=headers,
                       timeout=REQUEST_TIMEOUT, stream=stream,
                       allow_redirects=True)
    if resp.status_code in (429, 500, 502, 503, 504):
        logger.warning("Got %s for %s — will retry", resp.status_code, resp.url)
        raise RetryableHTTPError(f"status={resp.status_code}")
    resp.raise_for_status()
    return resp


# ---------------------------------------------------------------------------
# OpenAlex discovery
# ---------------------------------------------------------------------------

def reconstruct_abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    positions: dict[int, str] = {}
    for word, idxs in inv.items():
        for i in idxs:
            positions[i] = word
    if not positions:
        return ""
    return " ".join(positions[i] for i in sorted(positions))


def normalise_doi(raw: str | None) -> str:
    if not raw:
        return ""
    return re.sub(r"^https?://(dx\.)?doi\.org/", "", raw, flags=re.I).strip()


def iter_openalex_works(
    session: requests.Session,
    *,
    issns: list[str],
    mailto: str,
    per_page: int = 100,
    from_date: str = "",
    to_date: str = "",
    oa_only: bool = False,
) -> Iterator[dict]:
    """Yield OpenAlex work records for a journal identified by ISSNs.

    OpenAlex accepts pipe-separated OR in filter values:
        primary_location.source.issn:0028-4793|1533-4406

    oa_only=True adds open_access.is_oa:true to the filter, returning only
    open-access articles (which typically have PMC deposits and JATS XML).
    """
    issn_filter = "|".join(issns)
    cursor = "*"
    while cursor:
        filter_parts = [f"primary_location.source.issn:{issn_filter}"]
        if from_date:
            filter_parts.append(f"from_publication_date:{from_date}")
        if to_date:
            filter_parts.append(f"to_publication_date:{to_date}")
        if oa_only:
            filter_parts.append("open_access.is_oa:true")

        params: dict = {
            "filter": ",".join(filter_parts),
            "sort": "publication_date:desc",
            "per-page": per_page,
            "cursor": cursor,
        }
        if mailto:
            params["mailto"] = mailto

        try:
            resp = fetch(session, f"{OPENALEX_BASE}/works", params=params,
                         accept="application/json")
        except Exception as e:
            logger.error("OpenAlex request failed: %s", e)
            return

        data = resp.json()
        results = data.get("results") or []
        if not results:
            return
        for w in results:
            yield w
        cursor = data.get("meta", {}).get("next_cursor")
        if not cursor:
            return


# ---------------------------------------------------------------------------
# Europe PMC: PMCID resolution + JATS full-text
# ---------------------------------------------------------------------------

def resolve_pmcid_via_epmc(session: requests.Session, doi: str
                            ) -> tuple[str, bool]:
    """Return (pmcid, has_fulltext_xml).  Both empty/False on failure."""
    if not doi:
        return "", False
    params = {
        "query": f'DOI:"{doi}"',
        "format": "json",
        "resultType": "lite",
    }
    try:
        resp = fetch(session, f"{EPMC_BASE}/search", params=params,
                     accept="application/json")
    except Exception as e:
        logger.debug("EPMC search failed for DOI %s: %s", doi, e)
        return "", False

    data = resp.json()
    hits = (data.get("resultList") or {}).get("result") or []
    if not hits:
        return "", False
    h = hits[0]
    pmcid = h.get("pmcid") or ""
    in_epmc = (h.get("inEPMC") == "Y") or (h.get("hasFullTextXML") == "Y")
    return pmcid, in_epmc


# ---------------------------------------------------------------------------
# JATS XML parsing
# ---------------------------------------------------------------------------

def local_name(el) -> str:
    tag = getattr(el, "tag", None)
    if not isinstance(tag, str):
        return ""
    return etree.QName(el).localname


def fetch_jats(session: requests.Session, pmcid: str) -> bytes | None:
    """Fetch JATS XML for *pmcid*.

    Priority:
      1. Europe PMC fullTextXML  (fast, preferred)
      2. NCBI E-utilities efetch  (fallback — covers author manuscripts not in EPMC OA)
    """
    # ── 1. Europe PMC ────────────────────────────────────────────────────────
    epmc_url = f"{EPMC_BASE}/{pmcid}/fullTextXML"
    try:
        resp = fetch(session, epmc_url, accept="application/xml")
        ct = resp.headers.get("Content-Type", "").lower()
        if "xml" in ct or resp.content.lstrip()[:5] == b"<?xml":
            return resp.content
    except Exception as e:
        logger.debug("EPMC fullTextXML %s: %s", pmcid, e)

    # ── 2. NCBI E-utilities efetch (fallback) ────────────────────────────────
    pmcid_num = pmcid.replace("PMC", "").strip()
    if not pmcid_num.isdigit():
        return None
    try:
        time.sleep(0.34)   # NCBI rate limit: ≤3 req/s unauthenticated
        resp = fetch(
            session, NCBI_EFETCH,
            params={"db": "pmc", "id": pmcid_num, "rettype": "xml", "retmode": "xml"},
            accept="application/xml",
        )
        if b"<article" in resp.content[:2000]:
            logger.debug("NCBI efetch fallback succeeded for %s", pmcid)
            return resp.content
    except Exception as e:
        logger.debug("NCBI efetch %s: %s", pmcid, e)

    return None


def ncbi_lookup_pmcid(session: requests.Session, doi: str) -> str:
    """Search NCBI PMC for a DOI and return PMC ID string (e.g. 'PMC12345678').

    Used as a fallback when EPMC's search returns no PMCID.
    Returns empty string on failure.
    """
    try:
        time.sleep(0.34)
        resp = fetch(
            session, NCBI_ESEARCH,
            params={"db": "pmc", "term": f"{doi}[doi]",
                    "retmode": "json", "retmax": "1"},
        )
        ids = resp.json().get("esearchresult", {}).get("idlist", [])
        if ids:
            return f"PMC{ids[0]}"
    except Exception as e:
        logger.debug("NCBI esearch for %s: %s", doi, e)
    return ""


def find_data_availability_node(root: etree._Element) -> etree._Element | None:
    """Locate the Data Availability / Data Sharing section in JATS XML."""
    # 1) Explicit sec-type attribute
    for sec_type in (
        "data-availability", "data-statement", "data-availability-statement",
        "data-sharing", "supplementary-material",
    ):
        for prefix in ("", "{*}"):
            node = root.find(f".//{prefix}sec[@sec-type='{sec_type}']")
            if node is not None:
                return node

    # 2) Title heuristic
    keywords = (
        "data availability", "data sharing", "data, materials",
        "data and materials", "availability of data", "data access",
        "code availability",
    )
    for sec in root.iter():
        if local_name(sec) != "sec":
            continue
        title_el = next((c for c in sec if local_name(c) == "title"), None)
        if title_el is None:
            continue
        t = "".join(title_el.itertext()).strip().lower()
        if any(kw in t for kw in keywords):
            return sec

    # 3) notes block
    for notes_type in ("data-availability", "data-statement"):
        for prefix in ("", "{*}"):
            node = root.find(f".//{prefix}notes[@notes-type='{notes_type}']")
            if node is not None:
                return node

    return None


def text_of_node(node: etree._Element) -> str:
    return re.sub(r"\s+", " ", "".join(node.itertext())).strip()


def match_dataset_platform(url: str) -> str | None:
    low = url.lower()
    for needle, label in DATASET_DOMAINS.items():
        if needle.lower() in low:
            return label
    return None


def collect_ref_nodes(root: etree._Element, rids: list[str]) -> list[etree._Element]:
    found: list[etree._Element] = []
    rid_set = set(rids)
    for el in root.iter():
        if local_name(el) == "ref" and el.get("id") in rid_set:
            found.append(el)
    return found


def extract_dataset_refs(da_node: etree._Element,
                         root: etree._Element) -> list[DatasetRef]:
    """Extract dataset URLs from a Data Availability XML node.

    Three strategies:
      1. <ext-link xlink:href="..."> elements inside the section.
      2. Plain-text URLs in the DA text.
      3. <xref ref-type="bibr"> cross-references → follow into bibliography.
    """
    refs: list[DatasetRef] = []
    seen: set[str] = set()
    da_text = text_of_node(da_node)

    def add(url: str, ctx: str) -> None:
        # Strip common trailing punctuation; also strip LaTeX \url{...} closing brace
        url = url.rstrip(".,);>\"'}\\")
        if not url:
            return
        platform = match_dataset_platform(url)
        if not platform or url in seen:
            return
        seen.add(url)
        refs.append(DatasetRef(url=url, platform=platform, context=ctx[:300]))

    # 1) <ext-link>
    for link in da_node.iter():
        if local_name(link) != "ext-link":
            continue
        href = (
            link.get("{http://www.w3.org/1999/xlink}href")
            or link.get("href")
            or ""
        ).strip()
        if href:
            add(href, da_text)

    # 2) Plain-text URLs
    for m in re.finditer(r"https?://[^\s)\]\"'<>]+", da_text):
        add(m.group(0), da_text)

    # 3) Follow bibliography references
    rids: list[str] = []
    for xref in da_node.iter():
        if local_name(xref) != "xref":
            continue
        if xref.get("ref-type") not in ("bibr", None):
            continue
        rid = xref.get("rid")
        if rid:
            rids.extend(rid.split())

    for ref_node in collect_ref_nodes(root, rids):
        ref_text = text_of_node(ref_node)
        for link in ref_node.iter():
            if local_name(link) == "ext-link":
                href = (
                    link.get("{http://www.w3.org/1999/xlink}href")
                    or link.get("href")
                    or ""
                ).strip()
                if href:
                    add(href, ref_text)
        for m in re.finditer(r"https?://[^\s)\]\"'<>]+", ref_text):
            add(m.group(0), ref_text)
        for pub_id in ref_node.iter():
            if local_name(pub_id) == "pub-id":
                if (pub_id.get("pub-id-type") or "").lower() == "doi":
                    doi_text = (pub_id.text or "").strip()
                    if doi_text:
                        add(f"https://doi.org/{doi_text}", ref_text)

    return refs


def has_negative_phrase(text: str) -> bool:
    low = (text or "").lower()
    return any(p in low for p in NEGATIVE_PHRASES)


# ---------------------------------------------------------------------------
# Article builder
# ---------------------------------------------------------------------------

def build_article_from_openalex(work: dict, journal_key: str) -> Optional[Article]:
    doi = normalise_doi(work.get("doi"))
    if not doi:
        return None

    cfg = JOURNALS[journal_key]
    title = (work.get("title") or "").strip()
    authors = [
        (a.get("author") or {}).get("display_name", "")
        for a in (work.get("authorships") or [])
    ]
    authors = [a for a in authors if a]
    published = work.get("publication_date") or ""
    abstract = reconstruct_abstract(work.get("abstract_inverted_index"))

    # Build canonical article URL from DOI
    url = cfg["url_template"].format(doi=doi)

    return Article(
        journal=journal_key,
        bench=cfg["bench"],
        title=title,
        doi=doi,
        openalex_id=work.get("id", ""),
        pmcid="",
        url=url,
        authors=authors,
        published=published,
        abstract=abstract,
    )


def enrich_with_jats(session: requests.Session, article: Article) -> None:
    """Try to fetch JATS XML and fill data_availability + datasets.

    Never raises — failure is silent (article.has_data stays False).
    """
    xml_bytes = fetch_jats(session, article.pmcid)
    if not xml_bytes:
        return

    try:
        root = etree.fromstring(xml_bytes)
    except etree.XMLSyntaxError as e:
        logger.debug("Bad XML for %s: %s", article.pmcid, e)
        return

    da_node = find_data_availability_node(root)
    if da_node is None:
        return

    article.data_availability = text_of_node(da_node)
    datasets = extract_dataset_refs(da_node, root)

    if datasets and not (has_negative_phrase(article.data_availability) and not datasets):
        article.datasets = datasets
        article.has_data = True


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

def safe_path_doi(doi: str) -> str:
    """Turn a DOI into a filesystem-safe filename stem."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", doi or "no_doi")


def save_metadata(article: Article, bench_root: Path) -> None:
    """bench_root is already bench-specific (e.g. data/clinical/).
    Metadata goes to {bench_root}/metadata/{journal}/{doi}.json
    """
    meta_dir = bench_root / "metadata" / article.journal
    meta_dir.mkdir(parents=True, exist_ok=True)
    stem = safe_path_doi(article.doi)
    meta_path = meta_dir / f"{stem}.json"
    with meta_path.open("w", encoding="utf-8") as f:
        json.dump(asdict(article), f, ensure_ascii=False, indent=2)


SUMMARY_HEADER = [
    "journal", "bench", "doi", "pmcid", "title", "authors",
    "published", "url", "n_datasets", "has_data", "platforms",
    "data_availability_snippet",
]

DATASETS_HEADER = [
    "journal", "bench", "doi", "pmcid", "article_title", "article_url",
    "dataset_url", "dataset_platform", "context_snippet",
]


def append_summary_row(article: Article, csv_path: Path) -> None:
    new_file = not csv_path.exists()
    with csv_path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        if new_file:
            writer.writerow(SUMMARY_HEADER)
        platforms = sorted({d.platform for d in article.datasets})
        da_snippet = (article.data_availability or "")[:200]
        writer.writerow([
            article.journal,
            article.bench,
            article.doi,
            article.pmcid,
            article.title,
            "; ".join(article.authors[:5]),   # first 5 authors
            article.published,
            article.url,
            len(article.datasets),
            article.has_data,
            "|".join(platforms),
            da_snippet,
        ])


def append_dataset_rows(article: Article, csv_path: Path) -> None:
    if not article.datasets:
        return
    new_file = not csv_path.exists()
    with csv_path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        if new_file:
            writer.writerow(DATASETS_HEADER)
        for ds in article.datasets:
            writer.writerow([
                article.journal,
                article.bench,
                article.doi,
                article.pmcid,
                article.title,
                article.url,
                ds.url,
                ds.platform,
                ds.context,
            ])


# ---------------------------------------------------------------------------
# Per-journal collection pipeline
# ---------------------------------------------------------------------------

def collect_journal(
    session: requests.Session,
    *,
    journal_key: str,
    per_journal: int,
    output_root: Path,
    mailto: str,
    from_date: str,
    to_date: str,
    already_seen_dois: set[str],
    oa_only: bool = False,
) -> list[Article]:
    """Scrape one journal.  per_journal <= 0 means unlimited."""
    cfg = JOURNALS[journal_key]
    limit_str = "unlimited" if per_journal <= 0 else str(per_journal)
    oa_tag = " [OA only]" if oa_only else ""
    logger.info("=== %s [%s]%s → target %s articles ===",
                cfg["label"], cfg["bench"], oa_tag, limit_str)

    kept: list[Article] = []
    seen_local: set[str] = set()
    stats = dict(examined=0, dup=0, no_doi=0, no_pmcid=0, kept=0)

    pbar = tqdm(
        total=per_journal if per_journal > 0 else None,
        desc=f"{journal_key}",
        unit="art",
    )

    for work in iter_openalex_works(
        session,
        issns=cfg["issns"],
        mailto=mailto,
        from_date=from_date,
        to_date=to_date,
        oa_only=oa_only,
    ):
        if 0 < per_journal <= len(kept):
            break

        stats["examined"] += 1

        article = build_article_from_openalex(work, journal_key)
        if article is None:
            stats["no_doi"] += 1
            continue
        if article.doi in seen_local or article.doi in already_seen_dois:
            stats["dup"] += 1
            continue
        seen_local.add(article.doi)

        # Attempt PMCID resolution + JATS enrichment
        pmcid, in_epmc = resolve_pmcid_via_epmc(session, article.doi)
        if not pmcid:
            # Fallback: try NCBI PMC search by DOI
            pmcid = ncbi_lookup_pmcid(session, article.doi)
            in_epmc = bool(pmcid)
        if pmcid:
            article.pmcid = pmcid
            article.pdf_url = EPMC_PDF_TPL.format(pmcid=pmcid)
        else:
            stats["no_pmcid"] += 1

        if pmcid:   # try JATS enrichment whenever we have a PMCID
            enrich_with_jats(session, article)

        # Save regardless of whether datasets were found
        save_metadata(article, output_root)
        append_summary_row(article, output_root / "summary.csv")
        append_dataset_rows(article, output_root / "datasets.csv")

        already_seen_dois.add(article.doi)
        kept.append(article)
        stats["kept"] = len(kept)
        pbar.update(1)

        has_str = f"{len(article.datasets)}ds" if article.has_data else "no-data"
        logger.debug("  [%d] %s  pmcid=%s  %s",
                     len(kept), article.doi, article.pmcid or "—", has_str)

    pbar.close()
    with_data = sum(1 for a in kept if a.has_data)
    logger.info(
        "%s: examined=%d  kept=%d  with_data=%d  dup=%d  no_pmcid=%d",
        journal_key, stats["examined"], stats["kept"],
        with_data, stats["dup"], stats["no_pmcid"],
    )
    return kept


# ---------------------------------------------------------------------------
# Summary writer (full run)
# ---------------------------------------------------------------------------

def write_run_report(articles: list[Article], bench_root: Path) -> None:
    """Write a per-bench summary.  bench_root is bench-specific (e.g. data/clinical/)."""
    report_path = bench_root / "run_report.csv"
    with report_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["bench", "journal", "total", "with_data", "dataset_links"])
        from collections import defaultdict
        by_journal: dict[str, list[Article]] = defaultdict(list)
        for a in articles:
            by_journal[a.journal].append(a)
        for jkey in JOURNALS:
            arts = by_journal.get(jkey, [])
            if not arts:
                continue
            cfg = JOURNALS[jkey]
            writer.writerow([
                cfg["bench"],
                cfg["label"],
                len(arts),
                sum(1 for a in arts if a.has_data),
                sum(len(a.datasets) for a in arts),
            ])
    logger.info("Run report → %s", report_path)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Biostats Bench Scraper — Bench-Clinical & Bench-Genomics"
    )
    parser.add_argument(
        "--bench",
        choices=["clinical", "genomics", "all"],
        default="all",
        help="which bench track to scrape (default: all)",
    )
    parser.add_argument(
        "--journals",
        nargs="+",
        choices=list(JOURNALS.keys()),
        default=None,
        help="specific journal keys to scrape (overrides --bench if set)",
    )
    parser.add_argument(
        "--per-journal",
        type=int,
        default=100,
        help="max articles to keep per journal (default: 100). "
             "Use 0 for unlimited.",
    )
    parser.add_argument(
        "--from-date",
        default="",
        help="only articles with publication_date >= this ISO date (e.g. 2022-01-01)",
    )
    parser.add_argument(
        "--to-date",
        default="",
        help="only articles with publication_date <= this ISO date (e.g. 2023-12-31)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).parent / "data",
        help="output directory (default: ./data)",
    )
    parser.add_argument(
        "--mailto",
        default="",
        help="contact email for the OpenAlex polite pool (strongly recommended)",
    )
    parser.add_argument("--verbose", "-v", action="store_true")
    parser.add_argument(
        "--oa-only",
        action="store_true",
        help="only fetch open-access articles (adds open_access.is_oa:true to OpenAlex filter). "
             "Useful for subscription journals where only OA articles have PMC deposits.",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    if not args.mailto:
        logger.warning(
            "No --mailto provided. OpenAlex will throttle you (anonymous pool). "
            "Pass --mailto you@example.com for the polite pool."
        )

    # Determine which journals to scrape
    if args.journals:
        target_journals = args.journals
    elif args.bench == "all":
        target_journals = list(JOURNALS.keys())
    else:
        target_journals = [k for k, v in JOURNALS.items() if v["bench"] == args.bench]

    logger.info(
        "Scraping %d journal(s): %s",
        len(target_journals),
        ", ".join(target_journals),
    )
    if args.from_date or args.to_date:
        logger.info(
            "Date range: %s → %s",
            args.from_date or "earliest",
            args.to_date or "latest",
        )

    args.output.mkdir(parents=True, exist_ok=True)
    session = make_session(args.mailto)

    # Pre-create bench-specific roots
    bench_roots: dict[str, Path] = {
        "clinical":  args.output / "clinical",
        "genomics":  args.output / "genomics",
    }
    for br in bench_roots.values():
        br.mkdir(parents=True, exist_ok=True)

    # Seed dedup set from existing metadata in BOTH bench roots (resume support)
    seen_dois: set[str] = set()
    for br in bench_roots.values():
        meta_root = br / "metadata"
        if meta_root.exists():
            for f in meta_root.rglob("*.json"):
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                    doi = d.get("doi") or ""
                    if doi:
                        seen_dois.add(doi)
                except Exception:
                    pass
    if seen_dois:
        logger.info("Resume: pre-loaded %d DOIs from existing metadata", len(seen_dois))

    # Group collected articles by bench so we can write separate reports
    by_bench: dict[str, list[Article]] = {"clinical": [], "genomics": []}

    for jkey in target_journals:
        bench_name = JOURNALS[jkey]["bench"]
        bench_root = bench_roots[bench_name]
        articles = collect_journal(
            session=session,
            journal_key=jkey,
            per_journal=args.per_journal,
            output_root=bench_root,
            mailto=args.mailto,
            from_date=args.from_date,
            to_date=args.to_date,
            already_seen_dois=seen_dois,
            oa_only=args.oa_only,
        )
        by_bench[bench_name].extend(articles)

    # Write per-bench run reports (only for benches that actually produced articles)
    for bench_name, articles in by_bench.items():
        if articles:
            write_run_report(articles, bench_roots[bench_name])

    everything = by_bench["clinical"] + by_bench["genomics"]

    total_with_data = sum(1 for a in everything if a.has_data)
    total_ds_links = sum(len(a.datasets) for a in everything)
    logger.info(
        "DONE. articles=%d  with_data=%d  dataset_links=%d",
        len(everything), total_with_data, total_ds_links,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
