"""Official-source access only. Every URL is checked against an allow-list of US government hosts before it is fetched.

* Federal Register: public JSON API (no key).
* CBP CSMS: bulletins are published on CBP's GovDelivery channel; there is no open listing feed, so a CSMS message is
  ingested by its official URL (see fetch_official_url).
* Sample fixtures: clearly labelled SYNTHETIC test data (never presented as official) for offline demos.
"""
from __future__ import annotations

import json
import re
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

import requests

from backend.app.core.config import settings
from backend.app.core.logging import get_logger

log = get_logger(__name__)
UA = {"User-Agent": "TariffRecoveryMonitor/0.1 (+official-sources-only)"}
FR_API = "https://www.federalregister.gov/api/v1/documents.json"
FR_FIELDS = ["document_number", "title", "html_url", "publication_date", "abstract", "action", "dates"]
FR_QUERIES = ["tariff refund", "IEEPA refund", "duty refund", "drawback", "reliquidation protest"]

ALLOWED = {
    "www.federalregister.gov": "FEDERAL_REGISTER",
    "federalregister.gov": "FEDERAL_REGISTER",
    "www.cbp.gov": "CBP_CSMS",
    "cbp.gov": "CBP_CSMS",
    "content.govdelivery.com": "CBP_CSMS",  # only the USDHSCBP account, enforced below
}


class SourceError(Exception):
    pass


def source_for_url(url: str) -> str:
    u = urlparse(url)
    if u.scheme != "https" or u.hostname not in ALLOWED:
        raise SourceError(f"Not an allowed official government source: {u.hostname or url}")
    if u.hostname == "content.govdelivery.com" and not u.path.startswith("/accounts/USDHSCBP/"):
        raise SourceError("Only the official CBP GovDelivery account (USDHSCBP) is allowed")
    return ALLOWED[u.hostname]


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "footer", "header"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "footer", "header") and self._skip:
            self._skip -= 1
        if tag in ("p", "div", "br", "li", "h1", "h2", "h3", "tr"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", "".join(p.parts))).strip()


def fetch_federal_register(per_query: int = 10, since: str | None = None) -> list[dict]:
    """Recent Federal Register documents from US CBP matching tariff-refund terms. Uses the API's own title/abstract/
    action/dates text (the full-text endpoint blocks automated clients)."""
    seen: dict[str, dict] = {}
    for term in FR_QUERIES:
        params: list[tuple[str, str]] = [("conditions[term]", term), ("order", "newest"), ("per_page", str(per_query)),
                                         ("conditions[agencies][]", "u-s-customs-and-border-protection")]
        params += [("fields[]", f) for f in FR_FIELDS]
        if since:
            params.append(("conditions[publication_date][gte]", since))
        try:
            r = requests.get(FR_API, params=params, headers=UA, timeout=30)
            r.raise_for_status()
        except requests.RequestException as exc:
            raise SourceError(f"Federal Register request failed: {exc.__class__.__name__}") from exc
        for d in r.json().get("results", []):
            if d["document_number"] in seen:
                continue
            text = "\n".join(x for x in (d.get("title"), d.get("action"), d.get("abstract"), d.get("dates")) if x)
            seen[d["document_number"]] = dict(
                source="FEDERAL_REGISTER", external_id=d["document_number"], title=d["title"], url=d["html_url"],
                published_date=date.fromisoformat(d["publication_date"]) if d.get("publication_date") else None, text=text)
    return list(seen.values())


def fetch_official_url(url: str) -> dict:
    """Fetch ONE official announcement page (e.g. a CSMS bulletin) by URL. Rejects non-government hosts."""
    source = source_for_url(url)
    try:
        r = requests.get(url, headers={**UA, "Accept": "text/html,application/xhtml+xml"}, timeout=30, allow_redirects=False)
        if r.is_redirect:  # a redirect could leave the allow-list: validate the target before following
            source_for_url(r.headers.get("Location", ""))
            r = requests.get(r.headers["Location"], headers=UA, timeout=30, allow_redirects=False)
        r.raise_for_status()
    except requests.RequestException as exc:
        raise SourceError(f"Could not fetch {url}: {exc.__class__.__name__}") from exc
    html = r.text
    t = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
    title = re.sub(r"\s+", " ", t.group(1)).strip() if t else url
    text = html_to_text(html)
    if len(text) < 200 or "Request Access" in title:
        raise SourceError("The page returned no readable announcement text (blocked or empty)")
    m = re.search(r"CSMS\s*#?\s*(\d{6,9})", text + title)
    ext = f"CSMS-{m.group(1)}" if m else urlparse(url).path.rstrip("/").split("/")[-1]
    return dict(source=source, external_id=ext, title=title[:500], url=url, published_date=None, text=text[:60000])


def load_sample() -> list[dict]:
    """SYNTHETIC announcements for offline demos. source=SAMPLE_FIXTURE so the UI never labels them official."""
    p = settings.data_dir / "announcements" / "sample_announcements.json"
    if not p.exists():
        return []
    out = []
    for a in json.loads(p.read_text(encoding="utf-8")):
        out.append(dict(source="SAMPLE_FIXTURE", external_id=a["external_id"], title=a["title"], url=a["url"],
                        published_date=date.fromisoformat(a["published_date"]), text=a["text"]))
    return out
