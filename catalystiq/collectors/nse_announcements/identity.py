"""Announcement identity namespaces - VERSIONED. Never edit a released namespace.

An identity key decides whether a feed item is an announcement we already hold.
Two namespaces exist:

nse_item_v1  (dedup algorithm 1, every feed - defined in models.compute_dedup_key)
    Title, pubDate, link and description. Unchanged since Step 1; every stored
    `dedup_key` with dedup_version 1 uses it. Golden vectors: tests/golden_vectors.py.

corporate_action_content_v2  (dedup algorithm 2, ONLY the Corporate_action feed)
    Why it exists: in Corporate_action every item of a feed build carries the same
    pubDate, and that value changes whenever NSE rebuilds the feed while the item
    content stays identical (observed 23/24-Nov-2026, docs/timestamp_anomalies.md
    section 3). Under algorithm 1 each rebuild re-stores the whole feed.

    What it matches: the item's three source fields title, link and description,
    after the normalisation below. It excludes exactly one field, pubDate, which is
    the field shown to be unreliable for this feed. Nothing else is dropped.

    Normalisation - the COMPLETE list of changes made before hashing:
      title, description: every run of whitespace characters (Python `\\s`, i.e.
          spaces, tabs, newlines and other Unicode whitespace) becomes one ordinary
          space, and leading/trailing whitespace is removed.
      link: used exactly as parsed (the parser already strips surrounding
          whitespace). No case change, no scheme/host/slash/query normalisation.
    Deliberately NOT done: case folding (unlike algorithm 1), Unicode
    normalisation, removing or rewriting punctuation, digits, dates, amounts,
    ratios or any word. So "RE 0.60" vs "RE 0.6", "30-Nov-2026" vs "30-NOV-2026",
    "Limited" vs "LIMITED" all produce DIFFERENT keys: a separate record that the
    event layer can review, never a silent merge.

    Encoding: sha256 of the UTF-8 JSON array
        ["corporate_action_content_v2", title, link, description]
    (compact separators, ensure_ascii=False). JSON keeps a missing field (null)
    distinct from an empty one and cannot be confused by delimiter characters;
    the namespace string inside the hash means no v2 key can equal a v1 key.

    Eligibility - algorithm 2 is applied ONLY when all of these hold, otherwise the
    item falls back to algorithm 1 and is flagged (a separate record, never a guess):
      * the item comes from the Corporate_action feed;
      * the raw <item> has no XML attributes and only the child elements title,
        link, description, pubDate, each at most once, with no nested elements
        (so "title + link + description" really is "the whole item minus pubDate");
      * title and description are both present.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from defusedxml.ElementTree import fromstring as safe_fromstring

NAMESPACE_V1 = "nse_item_v1"
NAMESPACE_V2 = "corporate_action_content_v2"
NAMESPACE_BY_ALGORITHM = {1: NAMESPACE_V1, 2: NAMESPACE_V2}

# The only feed algorithm 2 may ever be applied to. Extending it requires new
# evidence, a new namespace and a migration - never an edit to this set.
ALGORITHM_2_FEEDS = frozenset({"Corporate_action"})

_ALLOWED_CHILDREN = ("title", "link", "description", "pubDate")
_WS = re.compile(r"\s+")


class IdentityScopeError(ValueError):
    """Algorithm 2 was requested for a feed it does not apply to."""


def normalise_whitespace(text: str | None) -> str | None:
    """Collapse each whitespace run to one space and strip. None stays None."""
    if text is None:
        return None
    return _WS.sub(" ", text).strip()


def corporate_action_content_key(title_raw: str | None, link: str | None, description: str | None) -> str:
    """Algorithm 2 key (see module docstring). Pure; does not check eligibility."""
    payload = json.dumps([NAMESPACE_V2, normalise_whitespace(title_raw), link, normalise_whitespace(description)],
                         ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def structure_problem(raw_item: str | None) -> str | None:
    """None if the raw <item> has exactly the expected shape, else a reason."""
    if not raw_item:
        return "raw item missing"
    try:
        el = safe_fromstring(raw_item, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except Exception as exc:                       # noqa: BLE001 - any parse failure means "not eligible"
        return f"raw item does not parse: {type(exc).__name__}"
    if el.tag != "item":
        return f"root element is <{el.tag}>"
    if el.attrib:
        return f"<item> has attributes {sorted(el.attrib)}"
    seen: list[str] = []
    for child in el:
        if child.tag not in _ALLOWED_CHILDREN:
            return f"unexpected element <{child.tag}>"
        if child.tag in seen:
            return f"element <{child.tag}> appears more than once"
        if child.attrib:
            return f"<{child.tag}> has attributes {sorted(child.attrib)}"
        if len(child):
            return f"<{child.tag}> has nested elements"
        seen.append(child.tag)
    if (el.text or "").strip() or any((c.tail or "").strip() for c in el):
        return "<item> has loose text outside its elements"
    return None


@dataclass(frozen=True)
class Algorithm2Decision:
    key: str | None          # the algorithm-2 key, or None when not eligible
    reason: str | None       # why it is not eligible (None when eligible)


def algorithm2_for(source_feed: str, title_raw: str | None, link: str | None,
                   description: str | None, raw_item: str | None) -> Algorithm2Decision:
    """Decide whether an item may be identified by algorithm 2, and its key.

    Raises IdentityScopeError for any feed other than Corporate_action: calling it
    for another feed is a programming error, not a data problem.
    """
    if source_feed not in ALGORITHM_2_FEEDS:
        raise IdentityScopeError(f"algorithm 2 ({NAMESPACE_V2}) does not apply to feed {source_feed!r}")
    problem = structure_problem(raw_item)
    if problem is None and not title_raw:
        problem = "title missing"
    if problem is None and not description:
        problem = "description missing"
    if problem is not None:
        return Algorithm2Decision(None, problem)
    return Algorithm2Decision(corporate_action_content_key(title_raw, link, description), None)
