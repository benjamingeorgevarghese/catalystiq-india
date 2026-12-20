"""Turn a classified IPO item into the company timeline: issuer -> issue -> event (+ document).

Identity rules (exact, never fuzzy):
  1. An ISIN in the document's file name wins. If that ISIN's issuer has a different name,
     the item still joins it, and a 'name_differs_for_isin' flag records the difference.
  2. Otherwise the exact name key is used. If the matching issuer already has a different
     ISIN, the item is not linked at all: an 'isin_conflict' flag asks a human to decide.
  3. A new issuer whose loose key equals an existing issuer's gets a
     'possible_duplicate_issuer' flag. The two are never merged automatically.

Issue rules (one issue = one IPO attempt):
  * Draft offer documents, and documents with an unknown code, belong to the issuer
    only. They are the pipeline, not a live issue.
  * Other evidence joins the issuer's latest issue, unless that issue began more than
    365 days before the evidence date, or was listed more than 30 days before it. The
    30-day grace keeps post-listing advertisements with their issue. Otherwise a new
    issue starts.
  * Within one run, Offer_Documents is processed before Circulars. A listing notice
    therefore affects documents from later runs, not documents dated after it in the
    same run. This cannot matter in practice: the Circulars feed lists only today's
    notices, and the post-listing documents it governs arrive days later.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from catalystiq.ipo import config

from .classify import IPO_RELEVANCE, Classification, Flag, official_document_link
from .feed import FeedItem
from .identity import loose_key
from .store import IpoRepository

EVENT_FOR_DOC = {
    "draft_offer_document": "draft_filed",
    "red_herring_prospectus": "rhp_filed",
    "prospectus": "prospectus_filed",
    "advertisement": "advertisement_filed",
    "other_ipo_document": "other_document_filed",
}
EVENT_FOR_CIRCULAR = {"listing": "listing_circular", "trade_for_trade": "trade_for_trade_circular"}
ISSUER_ONLY_EVENTS = {"draft_filed", "other_document_filed"}
ISSUE_MAX_AGE = timedelta(days=365)
AFTER_LISTING_GRACE = timedelta(days=30)


def event_type_for(c: Classification) -> str:
    return EVENT_FOR_DOC[c.doc_type] if c.relevance == "ipo_document" else EVENT_FOR_CIRCULAR[c.circular_kind]


def resolve_issuer(repo: IpoRepository, c: Classification, item_id: int, now: datetime) -> int | None:
    if c.isin:
        row = repo.issuer_by_isin(c.isin)
        if row is not None:
            if row["name_key"] != c.name_key:
                repo.add_flag(Flag("name_differs_for_isin", "info",
                                   {"isin": c.isin, "issuer_name": row["display_name"], "item_name": c.company_name}),
                              now, item_id=item_id, issuer_id=row["id"])
            return row["id"]
    row = repo.issuer_by_name_key(c.name_key)
    if row is not None:
        if c.isin and row["isin"] is None:
            repo.set_issuer_isin(row["id"], c.isin)
        elif c.isin and row["isin"] != c.isin:
            repo.add_flag(Flag("isin_conflict", "warning",
                               {"issuer_isin": row["isin"], "item_isin": c.isin, "name": c.company_name}),
                          now, item_id=item_id, issuer_id=row["id"])
            return None
        return row["id"]
    loose = loose_key(c.name_key)
    issuer_id = repo.create_issuer(c.name_key, loose, c.company_name, c.isin, item_id, now)
    for other in repo.issuers_by_loose_key(loose, exclude_id=issuer_id):
        repo.add_flag(Flag("possible_duplicate_issuer", "warning",
                           {"new_name": c.company_name, "existing_name": other["display_name"],
                            "existing_issuer_id": other["id"]}),
                      now, item_id=item_id, issuer_id=issuer_id)
    return issuer_id


def open_issue_for(repo: IpoRepository, issuer_id: int, on_date: date) -> int | None:
    issue = repo.latest_issue(issuer_id)
    if issue is None:
        return None
    first, listings = repo.issue_dates(issue["id"])
    if on_date - first > ISSUE_MAX_AGE:
        return None
    if listings and on_date > max(listings) + AFTER_LISTING_GRACE:
        return None
    return issue["id"]


def apply_classification(repo: IpoRepository, item: FeedItem, item_id: int, classification_id: int,
                         c: Classification, now: datetime) -> int:
    """Link one IPO item into the timeline. Returns the number of new events (0 or 1)."""
    if c.relevance not in IPO_RELEVANCE:
        return 0
    event_type = event_type_for(c)
    link = item.link.strip() if official_document_link(item.link) else None
    if link and repo.event_exists(event_type, link):
        return 0          # the same document re-published in a changed item: already on the timeline
    issuer_id = resolve_issuer(repo, c, item_id, now)
    if issuer_id is None:
        return 0
    issue_id = None
    if event_type not in ISSUER_ONLY_EVENTS:
        on_date = c.pub_date or now.astimezone(config.EXCHANGE_TZ).date()
        issue_id = open_issue_for(repo, issuer_id, on_date)
        if issue_id is None:
            issue_id = repo.create_issue(issuer_id, item_id, now)
    added = repo.add_event(issuer_id=issuer_id, issue_id=issue_id, event_type=event_type, event_date=c.pub_date,
                           link=link, item_id=item_id, classification_id=classification_id, now=now)
    if link:
        doc_type = c.doc_type if c.relevance == "ipo_document" else event_type
        repo.register_document(url=link, doc_type=doc_type, issuer_id=issuer_id, issue_id=issue_id,
                               item_id=item_id, now=now)
    return int(added)
