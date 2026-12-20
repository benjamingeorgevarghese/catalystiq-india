"""AI annotation: ask a local model about each sampled filing, check its answer, and store it.

The model sees exactly what a person labelling sees: the company, NSE's subject and NSE's short text. It never
sees a human label, the rules' guess, or which half (practice/test) a filing is in.

Every answer is checked in code before it is accepted (the model's own promise of a JSON shape is not
trusted):
  * it must be a JSON object with exactly the expected fields and allowed values;
  * `evidence_quote` must appear word for word in the filing's text. A rejected quote means no answer: an
    explanation without real evidence is not kept;
  * "Can't tell" may come without a quote, but must then say what information is missing.

How strict the quote check is, is versioned (OUTPUT_VERSION; older versions stay, frozen):
  * output-v1: runs of spaces count as one space; a quote must be at least 8 characters.
  * output-v2: every letter, digit and punctuation mark must match, in order and with the same capitals; only
    spaces may differ ("andcancellation" in NSE's text matches "and cancellation", "( Acino )" matches
    "(Acino)"), except a space between two digits, so a number cannot be split or joined. A quote shorter than
    8 characters must be whole words of at least 3 characters; the review page flags it for a check unless it
    is NSE's whole subject line (a filing that only says "Buyback").

Retries: a filing gets one retry. With temperature 0 the same question always gets the same reply, so from
prompt-v3 on, a retry after a rejected answer sends the rejected reply back with what was wrong (REPAIRS).
A retry after a model error (a timeout, a server error) asks the same question again.

Practice before test: tuning (model choice, prompt changes) uses the 100 practice filings. The 200 test
filings are only run with a model + prompt + settings that already finished a full practice run.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from catalystiq.importance import labels as L
from catalystiq.importance import predictions as P
from catalystiq.importance.models import InferenceError, Model

PROMPT_VERSION = "prompt-v4"           # the prompt new runs use; older versions stay below, frozen
OUTPUT_VERSION = "output-v2"           # the answer checks new runs use; output-v1 stays, frozen
OUTPUT_VERSIONS = ("output-v1", "output-v2")

IMPORTANCE = {"High": "high", "Medium": "medium", "Low": "low", "Can't tell": "unclear"}
CATEGORIES = ("Financial results", "Order or contract", "Merger, acquisition or demerger", "Fund raising",
              "Dividend, bonus, split or buyback", "Management or board change", "Auditor change", "Credit rating",
              "Legal or regulatory action", "Default, insolvency or fraud", "Meeting or record date",
              "Compliance paperwork", "Analyst or investor meet", "Other")
DIRECTIONS = ("Positive", "Negative", "Neutral", "Unclear")
CONFIDENCE = ("Low", "Medium", "High")
FIELDS = ("evidence_quote", "event_category", "explanation", "missing_information", "importance",
          "potential_direction", "confidence")
MAX_EXPLANATION = 400
MAX_QUOTE = 500
MIN_QUOTE = 8
MIN_SHORT_QUOTE = 3          # output-v2: shorter quotes than MIN_QUOTE down to this, as whole words
MAX_MISSING = 5

# Field order matters: the model writes the evidence and its reasons before it commits to a level.
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "evidence_quote": {"type": "string", "maxLength": MAX_QUOTE},
        "event_category": {"type": "string", "enum": list(CATEGORIES)},
        "explanation": {"type": "string", "maxLength": MAX_EXPLANATION},
        "missing_information": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_MISSING},
        "importance": {"type": "string", "enum": list(IMPORTANCE)},
        "potential_direction": {"type": "string", "enum": list(DIRECTIONS)},
        "confidence": {"type": "string", "enum": list(CONFIDENCE)},
    },
    "required": list(FIELDS),
    "additionalProperties": False,
}


def _prompt_v1() -> str:
    """Frozen: practice run 1 used it (fingerprint pinned in the tests)."""
    g = L.GUIDE
    return f"""You classify one company announcement published by the National Stock Exchange of India (NSE).
You see only NSE's short text: the company, NSE's subject line and one or two sentences. You do not see the
attached document. Judge only from this text. Do not use outside knowledge about the company and do not guess
what the document says.

Fields:
- evidence_quote: copy the words from the text that your answer rests on, exactly as written, as one continuous
  piece. Do not change, shorten inside or add words. Leave it empty only when importance is "Can't tell".
- event_category: the closest of: {", ".join(CATEGORIES)}.
- explanation: one or two plain sentences, at most {MAX_EXPLANATION} characters, saying why.
- missing_information: what the text does not say that would change the answer (for example "order value not
  stated"). An empty list if nothing important is missing.
- importance: how much a shareholder would care today.
  High: {g["high"]}
  Medium: {g["medium"]}
  Low: {g["low"]}
  Can't tell: the text does not say what happened (for example only "Updates" with no detail). Choose this
  rather than guess.
- potential_direction: the likely effect of this news on the company, judged from the text only: Positive,
  Negative, Neutral (routine, no real effect) or Unclear (the text does not say enough). This is a reading of
  the news, not advice.
- confidence: Low, Medium or High: how sure you are about importance.

Answer with one JSON object only, in exactly this shape:
{json.dumps(OUTPUT_SCHEMA)}"""


# Invented examples (not from the sample): one per level, in the schema's field order. A test checks each
# one passes check_output against its own text.
EXAMPLES = (
    ("XYZ Industries Limited has informed the Exchange about receipt of an order worth Rs 450 crore from Indian "
     "Railways |SUBJECT: Bagging/Receiving of orders/contracts",
     {"evidence_quote": "receipt of an order worth Rs 450 crore", "event_category": "Order or contract",
      "explanation": "A large order with its value stated; the guide puts large orders under High.",
      "missing_information": [], "importance": "High", "potential_direction": "Positive", "confidence": "High"}),
    ("LMN Limited has informed the Exchange that CARE Ratings has reaffirmed the rating of its bank loans at "
     "CARE A+ (Stable) |SUBJECT: Credit Rating",
     {"evidence_quote": "reaffirmed the rating of its bank loans at CARE A+ (Stable)", "event_category": "Credit rating",
      "explanation": "An unchanged credit rating; the guide puts credit ratings under Medium.",
      "missing_information": [], "importance": "Medium", "potential_direction": "Neutral", "confidence": "High"}),
    ("ABC Limited has informed the Exchange about Closure of Trading Window |SUBJECT: Trading Window",
     {"evidence_quote": "Closure of Trading Window", "event_category": "Compliance paperwork",
      "explanation": "A trading-window notice is routine paperwork; the guide puts it under Low.",
      "missing_information": [], "importance": "Low", "potential_direction": "Neutral", "confidence": "High"}),
    ("PQR Limited has informed the Exchange about Updates |SUBJECT: Updates",
     {"evidence_quote": "", "event_category": "Other",
      "explanation": "The text only says an update was filed, not what it is about.",
      "missing_information": ["what the update is about"], "importance": "Can't tell",
      "potential_direction": "Unclear", "confidence": "High"}),
)


def _prompt_v2() -> str:
    """prompt-v1, plus: strict use of the text only, the guide's examples spelled out for NSE's subject names,
    a short quote, anchors for confidence, and four invented examples."""
    g = L.GUIDE
    examples = "\n\n".join(f"Text: {text}\nAnswer: {json.dumps(answer)}" for text, answer in EXAMPLES)
    return f"""You classify one company announcement published by the National Stock Exchange of India (NSE).

You see the company, NSE's subject line and NSE's short text. The subject is a category the company picks from
NSE's fixed list; the text often repeats it after "|SUBJECT:". You do not see the attached document.

Rules:
1. Use only what the text says. Do not add causes, effects, amounts, dates or links between events that the
   text does not state, and do not use outside knowledge about the company.
2. Decide importance with the guide below, not with how serious the words sound.
3. If the text does not say what happened, answer "Can't tell" rather than guess.

Importance guide (how much a shareholder would care today):
- High: {g["high"]}
- Medium: {g["medium"]}
- Low: {g["low"]}
- Can't tell: the text does not say what happened (for example only "Updates" or "General Updates" with no
  detail). Choose this rather than guess.
How the guide reads for NSE's common subjects:
- "Action(s) taken or orders passed" is action by a regulator, tax authority or court: High (the guide's
  "regulator action"), even when the details are missing; list the missing details.
- Schedules or intimations of analyst, investor or institutional meets and conference calls: Low (the guide's
  "analyst-meet schedules").
- Trading windows, newspaper copies, certificates, record dates, interest or redemption payments, insider-trading
  forms: Low.

Fields:
- evidence_quote: the shortest exact phrase from the text that shows what happened, usually 3 to 15 words, copied
  character for character as one continuous piece. Do not quote the whole text or the company name. Leave it
  empty only when importance is "Can't tell".
- event_category: the closest of: {", ".join(CATEGORIES)}. Use "Other" when none fits; do not force one.
- explanation: one or two plain sentences, at most {MAX_EXPLANATION} characters, linking the quote to the guide.
  Only facts from the text.
- missing_information: what the text does not say that could change the answer (for example "order value not
  stated"). An empty list if nothing important is missing.
- importance: High, Medium, Low or Can't tell, from the guide.
- potential_direction: the likely effect of this news on the company, judged from the text only: Positive,
  Negative, Neutral (routine, no real effect) or Unclear (the text does not say enough). This is a reading of
  the news, not advice.
- confidence: High when the text states the event plainly and the guide places it clearly; Medium when the guide
  fits but a detail that could change the level is missing; Low when two levels seem possible or the text is
  vague. If missing_information lists something that could change importance, do not answer High.

Examples (invented, not real filings):

{examples}

Answer with one JSON object only, in exactly this shape:
{json.dumps(OUTPUT_SCHEMA)}"""


# prompt-v4 adds one invented example: a vague subject whose text still names the event (not a sample filing).
EXAMPLES_V4 = EXAMPLES + (
    ("JKL Limited has informed the Exchange about commissioning of its new manufacturing plant at Hosur "
     "|SUBJECT: General Updates",
     {"evidence_quote": "commissioning of its new manufacturing plant", "event_category": "Other",
      "explanation": "The subject is vague, but the text says a new plant has started; news about the business, "
                     "Medium under the guide. Its size is not stated.",
      "missing_information": ["plant capacity and cost not stated"], "importance": "Medium",
      "potential_direction": "Positive", "confidence": "Medium"}),
)


def _prompt_v4() -> str:
    """prompt-v3's instructions, but the model must first read what the text says happened: "Can't tell" only
    when neither the subject nor the text names an event. Missing details lower confidence, not the answer."""
    g = L.GUIDE
    examples = "\n\n".join(f"Text: {text}\nAnswer: {json.dumps(answer)}" for text, answer in EXAMPLES_V4)
    return f"""You classify one company announcement published by the National Stock Exchange of India (NSE).

You see the company, NSE's subject line and NSE's short text. The subject is a category the company picks from
NSE's fixed list; the text often repeats it after "|SUBJECT:". You do not see the attached document.

First read: before deciding anything, find what the subject and the text say happened.
- The text often says more than the subject. A vague subject ("Updates", "General Updates", "Others", "Press
  Release") does not make a filing vague: if the text names an event (an acquisition, an agreement, an approval,
  a borrowing, a launch, a sale), that event is what happened. A press release's title is its content.
- When the subject or the text names a kind of event (for example an order, an allotment of shares, a buyback, a
  disinvestment), that event happened, even if no amount or detail is given.
- "Can't tell" is only for filings where neither the subject nor the text names any event: they only say that
  something was filed (for example "Updates", "Others", "Disclosure under Regulation 30", or no text).
- A missing detail (an amount, a name, a date) is never a reason for "Can't tell". Classify the event the text
  names with the guide; when the level depends on the missing detail (a large or a small order), choose the lower
  of the two levels it could be, list the detail in missing_information and lower your confidence.

Rules:
1. Use only what the text says. Do not add causes, effects, amounts, dates or links between events that the
   text does not state, and do not use outside knowledge about the company.
2. Decide importance with the guide below, not with how serious the words sound.
3. The same words always get the same answer, whichever company filed them.

Importance guide (how much a shareholder would care today):
- High: {g["high"]}
- Medium: {g["medium"]}
- Low: {g["low"]}
- Can't tell: neither the subject nor the text names an event (for example only "Updates" with no detail).
How the guide reads for NSE's common subjects:
- "Action(s) taken or orders passed" is action by a regulator, tax authority or court: High (the guide's
  "regulator action"), even when the details are missing; list the missing details.
- Schedules or intimations of analyst, investor or institutional meets and conference calls: Low (the guide's
  "analyst-meet schedules").
- Trading windows, newspaper copies, certificates, record dates, interest or redemption payments, insider-trading
  forms and plans, notices of meetings: Low.

Fields:
- evidence_quote: the shortest exact phrase from the text that shows what happened, usually 3 to 15 words, copied
  character for character as one continuous piece, with the same capital letters. Do not quote the whole text or
  the company name. Leave it empty only when importance is "Can't tell".
- event_category: the closest of: {", ".join(CATEGORIES)}. Use "Other" when none fits; do not force one.
- explanation: one or two plain sentences, at most {MAX_EXPLANATION} characters: what happened, then where the
  guide puts it. Only facts from the text.
- missing_information: what the text does not say that could change the answer (for example "order value not
  stated"). An empty list if nothing important is missing.
- importance: High, Medium, Low or Can't tell, from the guide.
- potential_direction: the likely effect of this news on the company, judged from the text only: Positive,
  Negative, Neutral (routine, no real effect) or Unclear (the text does not say enough). This is a reading of
  the news, not advice.
- confidence: High when the text states the event plainly and the guide places it clearly; Medium when the guide
  fits but a detail that could change the level is missing; Low when two levels seem possible or the text is
  vague.

Examples (invented, not real filings):

{examples}

Answer with one JSON object only, in exactly this shape:
{json.dumps(OUTPUT_SCHEMA)}"""


PROMPTS = {"prompt-v1": _prompt_v1, "prompt-v2": _prompt_v2, "prompt-v3": _prompt_v2, "prompt-v4": _prompt_v4}
# The correction sent with a retry after a rejected answer. prompt-v1 and prompt-v2 retried without one.
_REPAIR = ("Your answer was rejected: {problem}. Answer again for the same filing with one JSON object. "
                  "Copy evidence_quote from the text exactly, character for character, as one continuous piece, "
                  "without leaving out any words in the middle; or, if nothing in the text supports an answer, "
                  "leave it empty and answer \"Can't tell\".")
REPAIRS = {"prompt-v3": _REPAIR, "prompt-v4": _REPAIR}


def system_prompt(version: str | None = None) -> str:
    return PROMPTS[version or PROMPT_VERSION]()


def user_message(row: dict) -> str:
    return (f"Company: {row.get('company') or 'not given'}\n"
            f"NSE subject: {row.get('subject') or 'not given'}\n"
            f"Text: {row.get('text') or ''}")


def prompt_sha256(version: str | None = None, output_version: str | None = None) -> str:
    """Fingerprint of everything that shapes the model's answer apart from the filing itself, and of the checks
    that decide which answers are kept."""
    version = version or PROMPT_VERSION
    parts = [version, output_version or OUTPUT_VERSION, system_prompt(version), json.dumps(OUTPUT_SCHEMA, sort_keys=True),
             user_message({"company": "{company}", "subject": "{subject}", "text": "{text}"})]
    if version in REPAIRS:
        parts.append(REPAIRS[version])
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def text_sha256(text: str | None) -> str:
    return hashlib.sha256((text or "").encode()).hexdigest()


# ------------------------------------------------------------------ checking one answer
@dataclass
class Checked:
    outcome: str                  # one of predictions.OUTCOMES other than failed_inference
    answer: dict | None = None    # set only when outcome == "ok"
    problem: str | None = None


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _spaceless(s: str) -> str:
    """output-v2's comparison form: spaces dropped, except one space between two digits."""
    return re.sub(r"(?<!\d) | (?!\d)", "", _squash(s))


def quote_in_text(quote: str, filing_text: str | None, output_version: str | None = None) -> bool:
    if (output_version or OUTPUT_VERSION) == "output-v1":
        return _squash(quote) in _squash(filing_text or "")
    return _spaceless(quote) in _spaceless(filing_text or "")


def _whole_words(quote: str, filing_text: str | None) -> bool:
    found = re.search(r"(?<!\w)" + re.escape(_squash(quote)) + r"(?!\w)", _squash(filing_text or ""))
    return found is not None and re.search(r"[^\W_]", quote) is not None


def short_quote(quote: str | None, subject: str | None) -> bool:
    """An accepted quote that needs a person's check: shorter than MIN_QUOTE and not NSE's whole subject line."""
    quote = (quote or "").strip()
    return 0 < len(quote) < MIN_QUOTE and _spaceless(quote) != _spaceless(subject or "")


def check_output(raw: str, filing_text: str | None, output_version: str | None = None) -> Checked:
    output_version = output_version or OUTPUT_VERSION
    if output_version not in OUTPUT_VERSIONS:
        raise ValueError(f"unknown answer checks {output_version!r}")
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return Checked("invalid_json", problem="the reply is not JSON")
    if not isinstance(data, dict):
        return Checked("wrong_format", problem="the reply is not a JSON object")
    missing = [f for f in FIELDS if f not in data]
    extra = sorted(set(data) - set(FIELDS))
    if missing or extra:
        return Checked("wrong_format", problem="; ".join(
            ([f"missing field(s): {', '.join(missing)}"] if missing else [])
            + ([f"unexpected field(s): {', '.join(extra)}"] if extra else [])))
    for name, allowed in (("importance", IMPORTANCE), ("event_category", CATEGORIES),
                          ("potential_direction", DIRECTIONS), ("confidence", CONFIDENCE)):
        if data[name] not in allowed:
            return Checked("wrong_format", problem=f"{name} {data[name]!r} is not one of the allowed values")
    for name in ("explanation", "evidence_quote"):
        if not isinstance(data[name], str):
            return Checked("wrong_format", problem=f"{name} is not text")
    explanation, quote = data["explanation"].strip(), data["evidence_quote"].strip()
    if not explanation or len(explanation) > MAX_EXPLANATION:
        return Checked("wrong_format", problem=f"explanation must be 1-{MAX_EXPLANATION} characters")
    gaps = data["missing_information"]
    if not isinstance(gaps, list) or len(gaps) > MAX_MISSING or not all(isinstance(x, str) and x.strip() for x in gaps):
        return Checked("wrong_format", problem=f"missing_information must be a list of up to {MAX_MISSING} texts")
    if len(quote) > MAX_QUOTE:
        return Checked("wrong_format", problem=f"evidence_quote is longer than {MAX_QUOTE} characters")

    level = IMPORTANCE[data["importance"]]
    too_short = Checked("missing_evidence", problem="the quote is too short to support an answer")
    not_found = Checked("missing_evidence", problem="the quote is not in the filing's text word for word")
    if quote and output_version == "output-v1":
        if len(quote) < MIN_QUOTE:
            return too_short
        if not quote_in_text(quote, filing_text, output_version):
            return not_found
    elif quote:
        if not quote_in_text(quote, filing_text, output_version):
            return not_found
        if len(quote) < MIN_QUOTE and (len(quote) < MIN_SHORT_QUOTE or not _whole_words(quote, filing_text)):
            return too_short
    elif level != "unclear":
        return Checked("missing_evidence", problem="no quote from the filing supports the answer")
    elif not gaps:
        return Checked("missing_evidence", problem="Can't tell needs to say what information is missing")

    return Checked("ok", answer={"importance": level, "event_category": data["event_category"],
                                 "potential_direction": data["potential_direction"], "explanation": explanation,
                                 "evidence_quote": quote, "confidence": data["confidence"],
                                 "missing_information": [x.strip() for x in gaps]})


# ------------------------------------------------------------------ the run
class AnnotateError(Exception):
    """The run cannot start or cannot go on; the message says why in plain words."""


def open_labels_readonly(path: str | Path | None = None, sample: str | None = None) -> sqlite3.Connection:
    """The labels database, opened so that nothing can be written to it."""
    p = Path(path) if path else L.labels_db_path(sample)
    if not p.exists():
        raise AnnotateError(f"no sample yet ({p}): draw the filings first (viewer: Label filings, or "
                            "python3 -m catalystiq.importance sample)")
    conn = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    if conn.execute("PRAGMA application_id").fetchone()[0] != L.APPLICATION_ID:
        conn.close()
        raise AnnotateError(f"not a labels database (refused to use it): {p}")
    return conn


@dataclass
class RunResult:
    run_id: int
    split: str
    asked: int = 0                                     # filings sent to the model in this call
    outcomes: dict = field(default_factory=dict)       # final outcome of each filing asked now
    done_before: int = 0                               # filings this run had already finished
    remaining: int = 0                                 # filings of the split still to do after this call
    stopped: str | None = None                         # why the run stopped early, if it did


def run_identity(info, split: str, sample_version: str, prompt_version: str | None = None,
                 output_version: str | None = None) -> dict:
    """What makes two runs the same run: the split, the sample, the model, its runtime, the prompt, the answer
    checks (both inside prompt_sha256) and the settings."""
    return {"split": split, "sample_version": sample_version, "provider": info.provider, "model": info.name,
            "model_digest": info.digest, "runtime_version": info.runtime_version,
            "prompt_version": prompt_version or PROMPT_VERSION,
            "prompt_sha256": prompt_sha256(prompt_version, output_version),
            "output_version": output_version or OUTPUT_VERSION,
            "guide_version": L.SAMPLES[sample_version].guide if sample_version in L.SAMPLES else L.GUIDE_VERSION,
            "settings_json": json.dumps(info.settings, sort_keys=True)}


def practice_complete(ai_conn, identity: dict, practice_ids: set[int]) -> bool:
    """True when a practice run with the same model, runtime, prompt, answer checks and settings finished every
    practice filing."""
    ident = dict(identity, split="practice")
    row = ai_conn.execute("SELECT id FROM runs WHERE split='practice' AND sample_version=? AND provider=? AND model=? "
                          "AND model_digest=? AND runtime_version=? AND prompt_sha256=? AND settings_json=?",
                          [ident[k] for k in ("sample_version", "provider", "model", "model_digest",
                                              "runtime_version", "prompt_sha256", "settings_json")]).fetchone()
    return bool(row) and practice_ids <= P.finished_filings(ai_conn, row["id"])


def annotate(model: Model, labels_conn, ai_conn, split: str, *, limit: int | None = None,
             on_filing=None, prompt_version: str | None = None, output_version: str | None = None) -> RunResult:
    """Ask the model about each filing of `split` that this run has not finished, in sample order.

    Resumable: a filing with an accepted answer, or with both attempts used, is never sent again. A filing
    gets one retry after a rejected answer or a model error; a model that is not running, or not on this Mac,
    stops the run without recording anything for the filing.
    """
    if split not in ("practice", "test"):
        raise AnnotateError(f"unknown split {split!r}; use practice or test")
    prompt_version = prompt_version or PROMPT_VERSION
    if prompt_version not in PROMPTS:
        raise AnnotateError(f"unknown prompt {prompt_version!r}; use one of {', '.join(PROMPTS)}")
    output_version = output_version or OUTPUT_VERSION
    if output_version not in OUTPUT_VERSIONS:
        raise AnnotateError(f"unknown answer checks {output_version!r}; use one of {', '.join(OUTPUT_VERSIONS)}")
    rows = [dict(r) for r in labels_conn.execute("SELECT * FROM sample ORDER BY position")]
    if not rows:
        raise AnnotateError("the sample is empty: draw the filings first")
    versions = {r["sample_version"] for r in rows}
    if len(versions) != 1:
        raise AnnotateError(f"the sample mixes versions {sorted(versions)}; refused")
    sample_version = versions.pop()
    todo = [r for r in rows if r["split"] == split]
    try:
        info = model.info()
    except InferenceError as exc:
        raise AnnotateError(str(exc)) from exc
    identity = run_identity(info, split, sample_version, prompt_version, output_version)
    if split == "test" and not practice_complete(ai_conn, identity,
                                                 {r["announcement_id"] for r in rows if r["split"] == "practice"}):
        raise AnnotateError("the test filings are only run after a full practice run with the same model, "
                            "Ollama version, prompt, answer checks and settings. Run --split practice first.")
    system = system_prompt(prompt_version)
    with P.runner_lock(ai_conn):
        run_id = P.find_or_create_run(ai_conn, identity)
        finished = P.finished_filings(ai_conn, run_id)
        result = RunResult(run_id, split, done_before=sum(1 for r in todo if r["announcement_id"] in finished))
        for row in todo:
            ann_id = row["announcement_id"]
            if ann_id in finished:
                continue
            if limit is not None and result.asked >= limit:
                break
            result.asked += 1
            final = _ask(model, ai_conn, run_id, row, system, result, REPAIRS.get(prompt_version), output_version)
            if final is None:                         # the model is gone: stop the whole run
                result.asked -= 1
                break
            result.outcomes[final] = result.outcomes.get(final, 0) + 1
            if on_filing:
                on_filing(row, final, ai_conn, run_id)
        finished = P.finished_filings(ai_conn, run_id)
        result.remaining = sum(1 for r in todo if r["announcement_id"] not in finished)
    return result


def _ask(model: Model, ai_conn, run_id: int, row: dict, system: str, result: RunResult,
         repair: str | None = None, output_version: str | None = None) -> str | None:
    ann_id, digest = row["announcement_id"], text_sha256(row["text"])
    used, has_ok = P.filing_state(ai_conn, run_id, ann_id)
    outcome, retry = None, None
    if used and repair:                  # resuming a filing whose first answer was rejected before a stop
        last = ai_conn.execute("SELECT outcome, problem, raw_output FROM attempts WHERE run_id = ? AND "
                               "announcement_id = ? ORDER BY attempt_no DESC LIMIT 1", (run_id, ann_id)).fetchone()
        if last["outcome"] != "failed_inference" and last["raw_output"] is not None:
            retry = (last["raw_output"], repair.format(problem=last["problem"]))
    while not has_ok and used < P.MAX_ATTEMPTS:
        try:
            reply = model.generate(system, user_message(row), OUTPUT_SCHEMA, retry=retry)
        except InferenceError as exc:
            if exc.kind in ("not_running", "model_missing", "refused"):
                result.stopped = str(exc)
                return None
            P.record_attempt(ai_conn, run_id, ann_id, digest, "failed_inference", problem=f"{exc.kind}: {exc}")
            outcome, retry = "failed_inference", None
        else:
            checked = check_output(reply.text, row["text"], output_version)
            P.record_attempt(ai_conn, run_id, ann_id, digest, checked.outcome, problem=checked.problem,
                             raw_output=reply.text, answer=checked.answer, prompt_tokens=reply.prompt_tokens,
                             output_tokens=reply.output_tokens, seconds=reply.seconds)
            outcome = checked.outcome
            has_ok = outcome == "ok"
            retry = (reply.text, repair.format(problem=checked.problem)) if repair and not has_ok else None
        used += 1
    return outcome
