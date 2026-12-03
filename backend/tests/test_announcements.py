"""US government announcement monitoring: grounding, official-source allow-list, matching scope, de-duplication."""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from backend.app.models import AnnouncementAlert
from backend.app.services.announcements import extractor, service, sources

CHINA_NOTICE = dict(
    source="SAMPLE_FIXTURE", external_id="T-CHINA", title="SYNTHETIC - Refund of additional duties on electronics from China",
    url="about:test", published_date=None,
    text=("Refunds of additional duties are described for electronics of China under HTS 8504.40.\n"
          "The refund applies to entries made on or after January 1, 2025.\n"
          "Importers must submit requests no later than March 31, 2027.\n"
          "Refunds are only issued to the importer of record."))


def test_rules_extract_only_literal_facts():
    related, progs, method = extractor.extract(CHINA_NOTICE["title"], CHINA_NOTICE["text"])
    p = progs[0]
    assert related and method == "rules"
    assert p["countries"] == ["China"] and p["hts_codes"] == ["8504.40"]
    assert p["effective_date"] == "2025-01-01" and p["deadline"] == "2027-03-31"
    assert any("importer of record" in c for c in p["conditions"])
    assert p["quote"] in " ".join(CHINA_NOTICE["text"].split())


def test_negated_or_unrelated_notice_is_not_refund_related():
    related, progs, _ = extractor.extract("ACE maintenance", "No action is required. This notice does not concern tariffs or refunds.")
    assert not related and progs == []


def test_llm_output_is_dropped_unless_grounded(monkeypatch):
    class FakeLLM:
        available, mode = True, "fake"

        @staticmethod
        def complete_json(*a, **k):
            return {"refund_related": True, "programmes": [
                dict(name="Invented", quote="Refunds are guaranteed for everyone", hts_codes=["1234.56"], countries=["China"]),
                dict(name="Real", quote="Refunds are only issued to the importer of record.", hts_codes=["8504.40", "9999.99"],
                     countries=["China", "Narnia"], conditions=["Refunds are only issued to the importer of record.", "made up"],
                     effective_date_text="January 1, 2025", deadline_text="June 30, 2030"),
            ]}
    monkeypatch.setattr(extractor, "llm", FakeLLM)
    related, progs, method = extractor.extract(CHINA_NOTICE["title"], CHINA_NOTICE["text"])
    assert method == "fake+grounding" and len(progs) == 1  # invented programme discarded
    p = progs[0]
    assert p["hts_codes"] == ["8504.40"] and p["countries"] == ["China"]  # ungrounded values dropped
    assert p["conditions"] == ["Refunds are only issued to the importer of record."]
    assert p["effective_date"] == "2025-01-01" and p["deadline"] is None  # date string not in text -> rejected


@pytest.mark.parametrize("url,ok", [
    ("https://www.federalregister.gov/documents/2026/10/05/x", True),
    ("https://content.govdelivery.com/accounts/USDHSCBP/bulletins/abc", True),
    ("https://content.govdelivery.com/accounts/SOMEONEELSE/bulletins/abc", False),
    ("http://www.federalregister.gov/x", False),
    ("https://federalregister.gov.evil.example/x", False),
    ("https://example.com/csms", False)])
def test_only_official_hosts_are_allowed(url, ok):
    if ok:
        assert sources.source_for_url(url)
    else:
        with pytest.raises(sources.SourceError):
            sources.source_for_url(url)


def test_matching_dedupe_and_review_survive_refresh(db):
    sp = db.begin_nested()
    try:
        r1 = service.ingest(db, CHINA_NOTICE)
        assert r1["outcome"] == "new" and r1["alerts_created"] >= 1
        alerts = db.scalars(select(AnnouncementAlert)).all()
        assert {a.supplier_id for a in alerts} == {"SUP-1001"}  # the only China supplier
        a = alerts[0]
        assert a.strength == "STRONG" and a.matched_records["invoice_count"] > 0 and a.status == "NEW"
        # same announcement again: skipped, no second alert
        assert service.ingest(db, CHINA_NOTICE)["outcome"] == "duplicate"
        service.review_alert(db, a.alert_id, "DISMISSED", "tester", "checked")
        # changed text re-extracts but never duplicates the alert or resets the reviewer's decision
        changed = {**CHINA_NOTICE, "text": CHINA_NOTICE["text"] + "\nAdditional detail was added."}
        assert service.ingest(db, changed)["outcome"] == "updated"
        assert db.scalar(select(func.count()).select_from(AnnouncementAlert)) == len(alerts)
        db.refresh(a)
        assert a.status == "DISMISSED" and a.reviewer == "tester"
    finally:
        sp.rollback()


def test_country_scope_is_respected(db):
    """A China-only announcement must not flag the Swedish steel supplier just because the product word 'steel' appears."""
    sp = db.begin_nested()
    try:
        n = {**CHINA_NOTICE, "external_id": "T-STEEL", "text": CHINA_NOTICE["text"] + "\nIt also lists steel products of China."}
        service.ingest(db, n)
        assert "SUP-1004" not in {a.supplier_id for a in db.scalars(select(AnnouncementAlert))}
    finally:
        sp.rollback()


def test_court_ordered_ieepa_refund_title_is_recognised():
    related, _, _ = extractor.extract("Agency Information Collection Activities; Court-Ordered Refunds Under the International "
                                      "Emergency Economic Powers Act Worksheet", "CBP will submit an information collection request.")
    assert related
