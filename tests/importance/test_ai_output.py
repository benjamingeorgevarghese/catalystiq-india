"""Checking one AI answer: invalid output and missing evidence are rejected; the prompt is fixed and fair.
Both versions of the answer checks are tested: output-v1 stays exactly as it was for the runs made with it."""
import json

import pytest

from catalystiq.importance import annotate as A
from catalystiq.importance import labels as L

TEXT = "Acme Limited has informed the Exchange about receipt of an order worth Rs 120 crore |SUBJECT: Updates"
GOOD = {"evidence_quote": "receipt of an order worth Rs 120 crore", "event_category": "Order or contract",
        "explanation": "A large new order is reported.", "missing_information": [], "importance": "High",
        "potential_direction": "Positive", "confidence": "High"}


def reply(**changes) -> str:
    body = dict(GOOD)
    for k, v in changes.items():
        if v is ...:
            body.pop(k)
        else:
            body[k] = v
    return json.dumps(body)


def test_a_good_answer_is_accepted_and_normalised():
    c = A.check_output(reply(explanation="  A large new order.  ", missing_information=[" value  "]), TEXT)
    assert c.outcome == "ok" and c.problem is None
    assert c.answer == {"importance": "high", "event_category": "Order or contract", "potential_direction": "Positive",
                        "explanation": "A large new order.", "evidence_quote": GOOD["evidence_quote"],
                        "confidence": "High", "missing_information": ["value"]}


@pytest.mark.parametrize("raw, outcome", [
    ("", "invalid_json"),
    ("not json at all", "invalid_json"),
    ('{"importance": "High"', "invalid_json"),                                  # cut off
    ("```json\n" + json.dumps(GOOD) + "\n```", "invalid_json"),                 # wrapped in a code fence
    (None, "invalid_json"),
    (json.dumps([GOOD]), "wrong_format"),                                       # a list, not an object
    (json.dumps("High"), "wrong_format"),
    (reply(importance=...), "wrong_format"),                                    # a field missing
    (reply(evidence_quote=...), "wrong_format"),
    (reply(extra="x"), "wrong_format"),                                         # an unexpected field
    (reply(importance="Very high"), "wrong_format"),                            # not an allowed value
    (reply(importance="high"), "wrong_format"),                                 # wrong spelling of a value
    (reply(event_category="Big news"), "wrong_format"),
    (reply(potential_direction="Buy"), "wrong_format"),
    (reply(confidence=0.9), "wrong_format"),
    (reply(explanation=""), "wrong_format"),
    (reply(explanation="   "), "wrong_format"),
    (reply(explanation="x" * 401), "wrong_format"),
    (reply(explanation=3), "wrong_format"),
    (reply(missing_information="order value"), "wrong_format"),                 # not a list
    (reply(missing_information=["a", ""]), "wrong_format"),
    (reply(missing_information=["a"] * 6), "wrong_format"),
    (reply(evidence_quote=None), "wrong_format"),
    (reply(evidence_quote="x" * 501), "wrong_format"),
])
@pytest.mark.parametrize("checks", A.OUTPUT_VERSIONS)
def test_invalid_model_output_is_rejected(raw, outcome, checks):
    c = A.check_output(raw, TEXT, checks)
    assert (c.outcome, c.answer) == (outcome, None)
    assert c.problem


MADE_UP = [
    "",                                                     # no quote for a High answer
    "   ",
    "an order of Rs 120 crore",                             # reworded
    "receipt of an order worth Rs 150 crore",               # a number changed
    "RECEIPT OF AN ORDER WORTH RS 120 CRORE",               # capitals changed
    "receipt of an order ... Rs 120 crore",                 # shortened inside
    "The company won a big order",                          # invented
]


@pytest.mark.parametrize("checks", A.OUTPUT_VERSIONS)
@pytest.mark.parametrize("quote", MADE_UP)
def test_missing_or_made_up_evidence_is_rejected(quote, checks):
    c = A.check_output(reply(evidence_quote=quote), TEXT, checks)
    assert c.outcome == "missing_evidence" and c.answer is None and c.problem


@pytest.mark.parametrize("checks", A.OUTPUT_VERSIONS)
def test_a_quote_that_differs_only_in_runs_of_spaces_is_accepted(checks):
    assert A.check_output(reply(evidence_quote="receipt of  an order\nworth Rs 120 crore"), TEXT, checks).outcome == "ok"


def test_new_runs_use_output_v2_and_output_v1_is_kept():
    assert A.OUTPUT_VERSION == "output-v2" and A.OUTPUT_VERSIONS == ("output-v1", "output-v2")
    assert A.check_output(reply(), TEXT).outcome == "ok"
    with pytest.raises(ValueError, match="unknown answer checks"):
        A.check_output(reply(), TEXT, "output-v9")


# ------------------------------------------------------------------ output-v2: spacing
NSE = {   # real practice filings whose right quotes output-v1 rejected
    184: "Intimation regarding withdrawal of application for In-principle Approval andcancellation of the proposed "
         "preferential issue of Equity Shares and Convertible Warrants |SUBJECT: General Updates",
    215: "Orchid Pharma Limited has informed the Exchange regarding 'Announcement under Regulation 30 regarding the "
         "licensing and supply agreement with Arcera Life Sciences ( Acino )'. |SUBJECT: Updates",
}


@pytest.mark.parametrize("quote, text", [
    ("withdrawal of application for In-principle Approval and cancellation of the proposed preferential issue", NSE[184]),
    ("licensing and supply agreement with Arcera Life Sciences (Acino)", NSE[215]),
    ("receipt of anorder worth Rs 120crore", TEXT),          # a space missing next to a number is harmless
    ("receipt of an order worth Rs 120 crore|SUBJECT : Updates", TEXT),
])
def test_output_v2_ignores_spaces_that_change_nothing(quote, text):
    assert A.check_output(reply(evidence_quote=quote), text, "output-v1").outcome == "missing_evidence"
    assert A.check_output(reply(evidence_quote=quote), text, "output-v2").outcome == "ok"


@pytest.mark.parametrize("quote, text", [
    ("receipt of an order worth Rs 12 0 crore", TEXT),      # a number split
    ("an order worth Rs 4 50 crore", "an order worth Rs 450 crore"),
    ("an order worth Rs 450 crore", "an order worth Rs 4 50 crore"),   # two numbers joined
    ("receipt of an order worth Rs. 120 crore", TEXT),      # punctuation added
    ("receipt of an order worth Rs 120 crore.", TEXT),
    ("receipt of an order worth Rs 120 crores", TEXT),      # a letter added
    ("Receipt of an order worth Rs 120 crore", TEXT),       # capitals still count
    ("intimation regarding withdrawal of application for In-principle Approval", NSE[184]),
    ("Pending litigation(s)/dispute(s) or the outcome",     # a word changed (an answer the 8B gave)
     "Pendency of Litigation(s)/dispute(s) or the outcome impacting the Company"),
])
def test_output_v2_still_rejects_any_change_to_words_numbers_or_punctuation(quote, text):
    for checks in A.OUTPUT_VERSIONS:
        c = A.check_output(reply(evidence_quote=quote), text, checks)
        assert c.outcome == "missing_evidence" and c.problem == "the quote is not in the filing's text word for word"


# ------------------------------------------------------------------ output-v2: short quotes
BUYBACK = "Patanjali Foods Limited has informed the Exchange about Buyback |SUBJECT: Buyback"


def test_output_v2_keeps_a_short_quote_that_is_whole_words_and_flags_it_unless_it_is_the_subject():
    c = A.check_output(reply(evidence_quote="Buyback", event_category="Dividend, bonus, split or buyback"), BUYBACK)
    assert c.outcome == "ok" and c.answer["evidence_quote"] == "Buyback"
    assert not A.short_quote("Buyback", "Buyback")          # NSE's whole subject: meaningful as it stands
    assert A.check_output(reply(evidence_quote="order"), TEXT).outcome == "ok"
    assert A.short_quote("order", "Updates")                 # kept, but the review page asks for a check
    assert not A.short_quote(GOOD["evidence_quote"], "Updates") and not A.short_quote("", "Updates")
    for quote, text in (("Buyback", BUYBACK), ("order", TEXT)):
        c = A.check_output(reply(evidence_quote=quote), text, "output-v1")          # output-v1 never kept them
        assert c.problem == "the quote is too short to support an answer"


@pytest.mark.parametrize("quote", ["ord", "rder", "Rs", "of", "...", "120 cr"])
def test_output_v2_rejects_short_quotes_that_are_fragments_or_say_nothing(quote):
    c = A.check_output(reply(evidence_quote=quote), TEXT + " ...", "output-v2")
    assert c.outcome == "missing_evidence" and c.problem == "the quote is too short to support an answer"


def test_cant_tell_may_have_no_quote_only_if_it_says_what_is_missing():  # the same under both versions
    assert A.check_output(reply(importance="Can't tell", evidence_quote="", missing_information=["what happened"]),
                          TEXT).answer["importance"] == "unclear"
    c = A.check_output(reply(importance="Can't tell", evidence_quote="", missing_information=[]), TEXT)
    assert c.outcome == "missing_evidence"
    c = A.check_output(reply(importance="Can't tell", evidence_quote="something else entirely", missing_information=["x"]),
                       TEXT)
    assert c.outcome == "missing_evidence"                  # a quote, if given, must still be real


def test_no_text_means_no_quote_can_be_real():
    assert A.check_output(reply(), None).outcome == "missing_evidence"


def test_the_schema_and_the_checks_allow_the_same_values():
    props = A.OUTPUT_SCHEMA["properties"]
    assert list(props) == list(A.FIELDS) == A.OUTPUT_SCHEMA["required"]
    assert props["importance"]["enum"] == ["High", "Medium", "Low", "Can't tell"]
    assert set(A.IMPORTANCE.values()) == set(L.CHOICES)
    assert props["potential_direction"]["enum"] == ["Positive", "Negative", "Neutral", "Unclear"]
    assert props["confidence"]["enum"] == ["Low", "Medium", "High"]
    assert props["event_category"]["enum"] == list(A.CATEGORIES) and "Other" in A.CATEGORIES
    assert A.OUTPUT_SCHEMA["additionalProperties"] is False


@pytest.mark.parametrize("version", list(A.PROMPTS))
def test_every_prompt_uses_the_labelling_guide_and_only_the_filing(version):
    system = A.system_prompt(version)
    for level in L.IMPORTANCE:
        assert L.GUIDE[level] in system                      # same definitions a person labels with
    assert json.dumps(A.OUTPUT_SCHEMA) in system             # Ollama's advice: the schema in the prompt too
    user = A.user_message({"company": "Acme Limited", "subject": "Updates", "text": TEXT, "split": "test",
                           "stratum": "random", "position": 7})
    assert user == f"Company: Acme Limited\nNSE subject: Updates\nText: {TEXT}"   # nothing about halves or labels


def test_prompt_v1_is_frozen():
    """Practice run 1 used prompt-v1 with output-v1; its fingerprint must never change, so that run stays reproducible."""
    assert A.prompt_sha256("prompt-v1", "output-v1") == "996120e7f067c3ff1083cc3005a68ad50ad5c3e14866b4d9bdf01e199afd35a5"


def test_prompt_v2_is_frozen():
    """Practice run 2 used prompt-v2 (same instructions as v3, retries without a correction)."""
    assert A.prompt_sha256("prompt-v2", "output-v1") == "0f5b3090f508510fd3d81b4574878c1a54a58dadab2830346aff1378c46954df"


def test_prompt_v3_with_output_v1_is_frozen():
    """Practice runs 3 (Qwen3 4B) and 4 (Qwen3 8B) used prompt-v3 with output-v1."""
    assert A.prompt_sha256("prompt-v3", "output-v1") == "a832e5aeca3363f625131d85f86fc6655f4d0395ffa3acfd07704add9b6ba995"


def test_prompt_v3_with_output_v2_is_frozen():
    """Practice run 5 (Qwen3 4B) used prompt-v3 with output-v2."""
    assert A.prompt_sha256("prompt-v3", "output-v2") == "16f7f134feadd11bd14e9c3a3cfe4e61059db3fc0caef0057b749e52bbdb1f1a"


def test_prompt_v3_is_prompt_v2_with_a_correcting_retry():
    assert A.system_prompt("prompt-v3") == A.system_prompt("prompt-v2")
    assert "{problem}" in A.REPAIRS["prompt-v3"] and set(A.REPAIRS) == {"prompt-v3", "prompt-v4"}


def test_new_runs_use_prompt_v4_and_its_examples_pass_the_checks():
    assert A.PROMPT_VERSION == "prompt-v4" and A.REPAIRS["prompt-v4"] == A.REPAIRS["prompt-v3"]
    system = A.system_prompt()
    levels = set()
    for text, answer in A.EXAMPLES_V4:
        assert list(answer) == list(A.FIELDS)
        assert all(A.check_output(json.dumps(answer), text, v).outcome == "ok" for v in A.OUTPUT_VERSIONS)
        assert f"Text: {text}\nAnswer: {json.dumps(answer)}" in system
        levels.add(answer["importance"])
    assert levels == set(A.IMPORTANCE)                       # one example per level
    assert "shortest exact phrase" in system and "Do not quote the whole text" in system
    assert A.EXAMPLES_V4[:len(A.EXAMPLES)] == A.EXAMPLES          # v2/v3's examples unchanged, one added


def test_prompt_v4_reads_the_text_before_can_t_tell_and_names_no_company_from_the_sample(sampled):
    system = A.system_prompt("prompt-v4")
    assert "First read" in system and "never a reason for \"Can't tell\"" in system
    conn = A.open_labels_readonly(sampled)
    try:
        for r in conn.execute("SELECT company FROM sample"):
            assert r["company"] not in system                 # general rules only, no filing-specific hints
    finally:
        conn.close()


def test_the_prompt_fingerprint_is_stable_and_differs_by_version():
    first = A.prompt_sha256()
    assert first == A.prompt_sha256() == A.prompt_sha256(A.PROMPT_VERSION) and len(first) == 64
    assert len({A.prompt_sha256(v) for v in A.PROMPTS}) == len(A.PROMPTS)
    assert first == A.prompt_sha256(A.PROMPT_VERSION, A.OUTPUT_VERSION) != A.prompt_sha256(A.PROMPT_VERSION, "output-v1")
