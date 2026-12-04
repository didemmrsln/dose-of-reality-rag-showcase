"""classify.py — source type: domain rules first (script), the agent's label when unclear.

Counts are always given by type; commercial_web and other do not count as evidence.
"""
from urllib.parse import urlparse

PEER = ("pubmed.ncbi.nlm.nih.gov", "ncbi.nlm.nih.gov/pmc", "pmc.ncbi.nlm.nih.gov", "europepmc.org", "doi.org",
        "sciencedirect.com", "link.springer.com", "nature.com", "mdpi.com", "frontiersin.org", "plos.org",
        "wiley.com", "tandfonline.com", "academic.oup.com", "jamanetwork.com", "bmj.com", "thelancet.com",
        "nutritionj.biomedcentral.com", "biomedcentral.com", "cambridge.org", "karger.com", "sagepub.com",
        "cris.maastrichtuniversity.nl")   # university repository: record of a peer-reviewed article
PREPRINT = ("biorxiv.org", "medrxiv.org", "researchsquare.com", "ssrn.com", "preprints.org")
INSTITUTION = ("ods.od.nih.gov", "nih.gov", "fda.gov", "efsa.europa.eu", "who.int", "cdc.gov", "nhs.uk",
               "medlineplus.gov", "ec.europa.eu")
TYPES = ("peer_reviewed_primary", "review_or_meta", "preprint", "institution", "commercial_web", "other")
EVIDENCE_TYPES = ("peer_reviewed_primary", "review_or_meta")   # counted as 'evidence'; preprints are reported separately


def source_type(url, agent_label=None, agent_design=None):
    u = urlparse(url)
    host_path = (u.netloc + u.path).lower()
    if any(h in host_path for h in PREPRINT):
        return "preprint"
    if any(h in host_path for h in INSTITUTION) and "pmc" not in host_path and "pubmed" not in host_path:
        return "institution"
    if any(h in host_path for h in PEER):
        # type (primary study or review) from the agent's label; no label -> 'other' (not counted as evidence)
        if agent_design in ("review", "meta_analysis") or agent_label == "review_or_meta":
            return "review_or_meta"
        if agent_label == "peer_reviewed_primary" or agent_design in ("rct", "cohort", "case_control", "cross_sectional",
                                                                      "non_randomized_trial", "animal", "in_vitro"):
            return "peer_reviewed_primary"
        return "other"
    return agent_label if agent_label in TYPES and agent_label != "peer_reviewed_primary" else "commercial_web"
