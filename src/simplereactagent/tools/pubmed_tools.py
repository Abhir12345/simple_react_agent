"""PubMed / PubMed Central tools for a ReAct agent.

Tools
-----
- search_pubmed:          query -> PMIDs
- fetch_pubmed_articles:  PMIDs -> titles, abstracts, metadata
- fetch_full_text:        PMID/PMCID -> full text (open-access articles only)
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from typing import Any, Callable

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

EUTILS_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
PMC_BIOC_URL = "https://www.ncbi.nlm.nih.gov/research/bionlp/RESTful/pmcoa.cgi"

MAX_SEARCH_RESULTS = 100
FETCH_BATCH_SIZE = 100
DEFAULT_FULL_TEXT_CHARS = 20_000

_ID_PATTERN = re.compile(r"(?:PMC)?\d+", re.IGNORECASE)


def _build_session() -> requests.Session:
    """Session with a User-Agent and automatic retries on transient errors."""
    session = requests.Session()
    session.headers["User-Agent"] = "PubMedResearchAgent/1.0"

    retry = Retry(
        total=3,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
    )
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


SESSION = _build_session()


def _eutils_get(
    endpoint: str, params: dict[str, Any], timeout: int = 30
) -> requests.Response:
    """GET an E-utilities endpoint, attaching the API key if one is configured."""
    api_key = os.getenv("NCBI_API_KEY")
    if api_key:
        params = {**params, "api_key": api_key}

    response = SESSION.get(f"{EUTILS_URL}/{endpoint}", params=params, timeout=timeout)
    response.raise_for_status()
    return response


###########################################################
# Tool 1.
###########################################################
def search_pubmed(query: str, max_results: int = 10) -> dict:
    """Search PubMed and return the total hit count and matching PMIDs.

    Args:
        query: PubMed query, e.g. "sleep deprivation AND cognitive performance".
        max_results: Number of PMIDs to return (1-100).
    """
    if not query or not query.strip():
        raise ValueError("Query must not be empty.")

    max_results = max(1, min(int(max_results), MAX_SEARCH_RESULTS))

    response = _eutils_get(
        "esearch.fcgi",
        {
            "db": "pubmed",
            "term": query,
            "retmax": max_results,
            "retmode": "json",
            "sort": "relevance",
        },
    )
    payload = response.json()

    if "esearchresult" not in payload:
        raise RuntimeError(
            f"Unexpected PubMed response: {payload.get('error', payload)}"
        )

    result = payload["esearchresult"]
    return {"count": int(result["count"]), "pmids": result["idlist"]}


def _text(element: ET.Element | None) -> str:
    """All text inside an element, including nested tags (e.g. <i>, <sub>)."""
    if element is None:
        return ""
    return "".join(element.itertext()).strip()


def _parse_authors(article: ET.Element) -> list[str]:
    authors = []
    for author in article.findall("AuthorList/Author"):
        name = f"{author.findtext('ForeName', '')} {author.findtext('LastName', '')}".strip()
        name = name or author.findtext("CollectiveName", "").strip()
        if name:
            authors.append(name)
    return authors


def _parse_abstract(article: ET.Element) -> str:
    parts = []
    for section in article.findall("Abstract/AbstractText"):
        text = _text(section)
        label = section.get("Label")
        parts.append(f"{label}: {text}" if label else text)
    return "\n".join(parts)


def _parse_pubmed_article(node: ET.Element) -> dict | None:
    article = node.find("MedlineCitation/Article")
    if article is None:
        return None

    pub_date = article.find("Journal/JournalIssue/PubDate")
    publication_date = (
        " ".join(t.strip() for t in pub_date.itertext() if t.strip())
        if pub_date is not None
        else ""
    )

    ids = {
        aid.get("IdType"): (aid.text or "").strip()
        for aid in node.findall("PubmedData/ArticleIdList/ArticleId")
    }

    return {
        "pmid": node.findtext("MedlineCitation/PMID", default=""),
        "title": _text(article.find("ArticleTitle")),
        "abstract": _parse_abstract(article),
        "authors": _parse_authors(article),
        "journal": article.findtext("Journal/Title", default=""),
        "publication_date": publication_date,
        "doi": ids.get("doi", ""),
        "pmcid": ids.get("pmc", ""),
    }


###########################################################
# Tool 2.
###########################################################


def fetch_pubmed_articles(pmids: list[str]) -> list[dict]:
    """Fetch titles, abstracts and metadata for a list of PMIDs.

    Each result includes a `pmcid`. If it is non-empty, the article is in
    PubMed Central and `fetch_full_text` can be called with it; if it is an
    empty string, only the abstract is available.

    Args:
        pmids: PMIDs as returned by `search_pubmed`.
    """
    pmids = [str(p).strip() for p in pmids if str(p).strip()]
    if not pmids:
        return []

    articles = []
    for start in range(0, len(pmids), FETCH_BATCH_SIZE):
        batch = pmids[start : start + FETCH_BATCH_SIZE]
        response = _eutils_get(
            "efetch.fcgi",
            {"db": "pubmed", "id": ",".join(batch), "retmode": "xml"},
            timeout=60,
        )
        root = ET.fromstring(response.content)

        for node in root.findall(".//PubmedArticle"):
            parsed = _parse_pubmed_article(node)
            if parsed:
                articles.append(parsed)

    return articles


###########################################################
# Tool 3.
###########################################################


def fetch_full_text(
    identifier: str,
    max_chars: int | None = DEFAULT_FULL_TEXT_CHARS,
) -> dict | None:
    """Fetch the full text of an open-access article from PubMed Central.

    Args:
        identifier: A PMID or PMCID (e.g. "31452104" or "PMC6267067").
        max_chars: Truncate `full_text` to this many characters (None = no limit).

    Returns:
        A dict with `sections`, `full_text` and a `truncated` flag, or None if
        no full text is available (most PMIDs are not in the PMC open-access set).
    """
    identifier = str(identifier).strip()
    if not _ID_PATTERN.fullmatch(identifier):
        raise ValueError("Provide a valid PMID or PMCID.")
    identifier = identifier.upper()  # normalises "pmc123" -> "PMC123"; no-op for digits

    response = SESSION.get(f"{PMC_BIOC_URL}/BioC_json/{identifier}/unicode", timeout=60)
    if response.status_code == 404:
        return None
    response.raise_for_status()

    try:
        data = response.json()
    except ValueError:
        return None

    if isinstance(data, list):
        data = data[0] if data else {}

    documents = data.get("documents", [])
    if not documents:
        return None

    document = documents[0]
    sections = []
    for passage in document.get("passages", []):
        text = passage.get("text", "").strip()
        if not text:
            continue
        infons = passage.get("infons", {})
        sections.append(
            {
                "section": infons.get("section_type") or infons.get("type") or "body",
                "text": text,
            }
        )

    if not sections:
        return None

    full_text = "\n\n".join(s["text"] for s in sections)
    truncated = max_chars is not None and len(full_text) > max_chars
    if truncated:
        full_text = full_text[:max_chars]

    return {
        "identifier": identifier,
        "document_id": document.get("id"),
        "sections": sections,
        "full_text": full_text,
        "truncated": truncated,
    }


available_tools: dict[str, Callable[..., Any]] = {
    "search_pubmed": search_pubmed,
    "fetch_pubmed_articles": fetch_pubmed_articles,
    "fetch_full_text": fetch_full_text,
}


def run_tool(name: str, **kwargs: Any) -> Any:
    """Execute a tool by name; return errors as data so the agent can recover."""
    tool = available_tools.get(name)
    if tool is None:
        return {"error": f"Unknown tool '{name}'. Available: {sorted(available_tools)}"}
    try:
        return tool(**kwargs)
    except Exception as exc:  # tool boundary: any failure becomes an observation
        return {"error": f"{type(exc).__name__}: {exc}"}


# Some tests...
if __name__ == "__main__":
    results = search_pubmed(
        "sleep deprivation AND cognitive performance", max_results=5
    )
    print("Total results:", results["count"])

    papers = fetch_pubmed_articles(results["pmids"])
    if papers:
        print("\nTitle:", papers[0]["title"])
        print("Abstract:", papers[0]["abstract"][:500])

    with_pmc = next((p for p in papers if p["pmcid"]), None)
    if with_pmc:
        full = fetch_full_text(with_pmc["pmcid"], max_chars=500)
        print("\nFull text sample:", full["full_text"] if full else "not available")
    else:
        print("\nNone of these results have PMC full text.")