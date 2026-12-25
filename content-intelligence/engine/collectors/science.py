"""Peer-reviewed evidence: PubMed E-utilities first, Europe PMC as fallback and for citation counts."""
import re
import xml.etree.ElementTree as ET

from .. import config, http
from ..db import link
from ..http import SourceError
from ..timeutil import utcnow
from .base import Run

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
HIGH = "(systematic[sb] OR practice guideline[pt] OR meta-analysis[pt])"


def grade(pub_types, title, journal=""):
    """Study design -> (study_type, starting evidence level). Design only: it does not judge the quality of the study."""
    p, t = " ".join(pub_types).lower(), (title or "").lower()
    if "retract" in p or t.startswith("retracted"):
        return "Retracted", "none"
    if re.search(r"protocol\b", t):
        return "Protocol (no results)", "none"
    if "guideline" in p or re.search(r"clinical practice guideline|consensus statement|position stand", t):
        return "Guideline / consensus", "strong"
    if "cochrane" in (journal or "").lower():
        return "Cochrane review", "strong"
    if "meta-analysis" in p or "meta-analysis" in t:
        return "Meta-analysis", "strong"
    if "systematic review" in p or "systematic review" in t:
        return "Systematic review", "strong"
    if "randomized controlled trial" in p or re.search(r"randomi[sz]ed", t):
        return "Randomised trial", "moderate"
    if re.search(r"cohort|prospective|longitudinal", t):
        return "Cohort study", "limited"
    if "case reports" in p:
        return "Case report", "anecdotal"
    if "review" in p or "review" in t:
        return "Narrative review", "limited"
    return "Other primary research", "limited"


def parse_pubmed(xml):
    out = []
    for a in ET.fromstring(xml).iter("PubmedArticle"):
        txt = lambda path: "".join(n.itertext()).strip() if (n := a.find(path)) is not None else None  # noqa: E731,F821
        year = txt(".//JournalIssue/PubDate/Year") or (txt(".//JournalIssue/PubDate/MedlineDate") or "")[:4]
        doi = next((i.text for i in a.findall("./PubmedData/ArticleIdList/ArticleId") if i.get("IdType") == "doi"), None)
        out.append({"pmid": txt("./MedlineCitation/PMID"), "doi": doi, "title": txt(".//ArticleTitle"), "journal": txt(".//Journal/Title"),
                    "year": int(year) if year and year.isdigit() else None, "types": [p.text for p in a.findall(".//PublicationType") if p.text],
                    "abstract": " ".join("".join(n.itertext()) for n in a.findall(".//Abstract/AbstractText")) or None})
    return out


def store(con, run, source, topic, p, citations=None):
    if not p["title"]:
        return
    ext = f"pmid:{p['pmid']}" if p["pmid"] else f"doi:{p['doi']}" if p["doi"] else None
    if not ext:
        return
    st, lvl = grade(p["types"], p["title"], p["journal"])
    url = f"https://pubmed.ncbi.nlm.nih.gov/{p['pmid']}/" if p["pmid"] else f"https://doi.org/{p['doi']}"
    is_new = not con.execute("SELECT 1 FROM papers WHERE external_id=?", (ext,)).fetchone()
    con.execute("INSERT INTO papers(external_id,source_id,pmid,doi,url,title,journal,year,pub_types,study_type,evidence_level,citations,abstract,published_at,collected_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(external_id) DO UPDATE SET citations=IFNULL(excluded.citations,citations),pub_types=excluded.pub_types,"
                "study_type=excluded.study_type,evidence_level=excluded.evidence_level",
                (ext, source, p["pmid"], p["doi"], url, p["title"], p["journal"], p["year"], "; ".join(p["types"]), st, lvl, citations, p["abstract"],
                 str(p["year"]) if p["year"] else None, utcnow()))
    pid = con.execute("SELECT id FROM papers WHERE external_id=?", (ext,)).fetchone()[0]
    link(con, "paper", pid, [topic])
    run.count(is_new)


def _topics(con, topic):
    return con.execute("SELECT id, science_query q FROM topics WHERE active=1 AND science_query IS NOT NULL AND (? IS NULL OR id=?) ORDER BY fit DESC", (topic, topic)).fetchall()


def collect_pubmed(con, force=False, topic=None):
    cfg = config.settings()["science"]
    with Run(con, "pubmed", force) as run:
        def one(t):
            ids = []
            for q, n in ((f"({t['q']}) AND {HIGH}", cfg["results_per_topic"]), (f"({t['q']}) AND randomized controlled trial[pt]", cfg["results_per_topic"] // 3)):
                r = http.get(f"{EUTILS}/esearch.fcgi", {"db": "pubmed", "term": q, "retmode": "json", "retmax": n, "sort": "relevance", "mindate": "2012", "maxdate": "3000", "datetype": "pdat"}, pause=0.5)
                ids += r.json()["esearchresult"].get("idlist", [])
            if not ids:
                return
            r = http.get(f"{EUTILS}/efetch.fcgi", {"db": "pubmed", "id": ",".join(dict.fromkeys(ids)), "retmode": "xml"}, pause=0.5, timeout=60)
            for p in parse_pubmed(r.content):
                store(con, run, "pubmed", t["id"], p)
        for t in run.units(_topics(con, topic), cfg["refresh_hours"], lambda t: t["id"] + "|" + t["q"]):
            run.attempt(t["id"] + "|" + t["q"], lambda: one(t))
    return run


def collect_europepmc(con, force=False, topic=None):
    cfg = config.settings()["science"]
    with Run(con, "europepmc", force) as run:
        def one(t):
            q = f"({t['q']}) AND SRC:MED AND (PUB_TYPE:\"systematic review\" OR PUB_TYPE:\"meta-analysis\" OR PUB_TYPE:\"practice guideline\") AND FIRST_PDATE:[2012-01-01 TO 3000-12-31]"
            r = http.get(EPMC, {"query": q, "format": "json", "resultType": "core", "pageSize": cfg["results_per_topic"]}, pause=0.5)
            data = r.json()
            if "resultList" not in data:
                raise SourceError("Europe PMC answered without results")
            for x in data["resultList"]["result"]:
                store(con, run, "europepmc", t["id"], {
                    "pmid": x.get("pmid"), "doi": x.get("doi"), "title": x.get("title"), "journal": ((x.get("journalInfo") or {}).get("journal") or {}).get("title"),
                    "year": int(x["pubYear"]) if x.get("pubYear") else None, "types": (x.get("pubTypeList") or {}).get("pubType", []),
                    "abstract": re.sub(r"<[^>]+>", " ", x.get("abstractText") or "") or None}, x.get("citedByCount"))
        for t in run.units(_topics(con, topic), cfg["refresh_hours"], lambda t: t["id"] + "|" + t["q"]):
            run.attempt(t["id"] + "|" + t["q"], lambda: one(t))
    return run
