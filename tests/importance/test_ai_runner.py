"""The AI run, with a stand-in model: resumable, no duplicate processing, failures recorded, practice before
test, and the labels file, the main database and the rules baseline never change."""
import hashlib
import sqlite3
import threading

import pytest

from catalystiq.database.migrator import database_fingerprint
from catalystiq.importance import __main__ as cli
from catalystiq.importance import annotate as A
from catalystiq.importance import labels as L
from catalystiq.importance import models as M
from catalystiq.importance import predictions as P
from catalystiq.importance import rules as R
from tests.importance.fakes import FakeModel, answer, filing_text


def sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def conns(sampled):
    labels_conn = A.open_labels_readonly(sampled)
    ai_conn = P.connect(create=True)
    yield labels_conn, ai_conn
    labels_conn.close()
    ai_conn.close()


def split_ids(labels_conn, split):
    return [r[0] for r in labels_conn.execute("SELECT announcement_id FROM sample WHERE split=? ORDER BY position",
                                              (split,))]


def attempts(ai_conn):
    return [dict(r) for r in ai_conn.execute("SELECT * FROM attempts ORDER BY id")]


# ------------------------------------------------------------------ the happy path, five then the rest
def test_five_practice_filings_then_the_rest_without_repeats(conns, sampled, main_db):
    labels_conn, ai_conn = conns
    labels_before, main_before = sha(sampled), database_fingerprint(main_db)
    practice = split_ids(labels_conn, "practice")
    model = FakeModel()

    first = A.annotate(model, labels_conn, ai_conn, "practice", limit=5)
    assert (first.asked, first.outcomes, first.done_before, first.remaining) == (5, {"ok": 5}, 0, len(practice) - 5)
    assert [a["announcement_id"] for a in attempts(ai_conn)] == practice[:5]          # sample order

    rest = A.annotate(model, labels_conn, ai_conn, "practice")
    assert (rest.run_id, rest.asked, rest.done_before, rest.remaining) == (first.run_id, len(practice) - 5, 5, 0)
    again = A.annotate(model, labels_conn, ai_conn, "practice")                     # nothing left to do
    assert (again.asked, again.remaining) == (0, 0)
    assert len(model.calls) == len(practice) == len(attempts(ai_conn))                # each filing asked once

    a = attempts(ai_conn)[0]
    assert a["outcome"] == "ok" and a["importance"] == "high" and a["evidence_quote"]
    assert a["raw_output"] and a["text_sha256"] and a["prompt_tokens"] == 120
    run = P.runs(ai_conn)[0]
    assert (run["split"], run["model"], run["model_digest"], run["prompt_version"]) == \
        ("practice", "stand-in:4b", "sha256:standin", A.PROMPT_VERSION)
    assert run["prompt_sha256"] == A.prompt_sha256()
    assert sha(sampled) == labels_before and database_fingerprint(main_db) == main_before


def test_the_model_is_only_given_the_filing_never_a_label_or_its_half(conns):
    labels_conn, ai_conn = conns
    ann = split_ids(labels_conn, "practice")[0]
    rw = L.connect()                                       # a blind label exists for the first practice filing
    L.record_label(rw, ann, "low")
    rw.close()
    model = FakeModel()
    A.annotate(model, labels_conn, ai_conn, "practice", limit=3)
    rows = {r["announcement_id"]: dict(r) for r in labels_conn.execute("SELECT * FROM sample")}
    assert {c[0] for c in model.calls} == {A.system_prompt()}                        # same system prompt for all
    for (_, user, schema), ann_id in zip(model.calls, split_ids(labels_conn, "practice")):
        assert user == A.user_message(rows[ann_id]) and schema == A.OUTPUT_SCHEMA


# ------------------------------------------------------------------ invalid output, missing evidence, failures
def test_a_rejected_answer_gets_one_retry_that_says_what_was_wrong(conns):
    labels_conn, ai_conn = conns
    model = FakeModel(lambda user, n: "not json" if n == 1 else answer(user))
    result = A.annotate(model, labels_conn, ai_conn, "practice", limit=1)
    assert result.outcomes == {"ok": 1}
    assert [(a["attempt_no"], a["outcome"]) for a in attempts(ai_conn)] == [(1, "invalid_json"), (2, "ok")]
    assert attempts(ai_conn)[0]["raw_output"] == "not json" and attempts(ai_conn)[0]["importance"] is None
    assert model.retries[0] is None
    assert model.retries[1] == ("not json", A.REPAIRS["prompt-v3"].format(problem="the reply is not JSON"))
    assert model.calls[0][1] == model.calls[1][1]                       # the same filing, asked again


def test_frozen_prompts_retry_without_a_correction(conns):
    labels_conn, ai_conn = conns
    model = FakeModel(lambda user, n: "not json" if n == 1 else answer(user))
    A.annotate(model, labels_conn, ai_conn, "practice", limit=1, prompt_version="prompt-v2")
    assert model.retries == [None, None]


def test_a_filing_stopped_after_a_rejected_first_answer_resumes_with_the_correction(conns):
    labels_conn, ai_conn = conns

    def stop(user, n):
        if n == 1:
            return "not json"
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        A.annotate(FakeModel(stop), labels_conn, ai_conn, "practice", limit=1)
    second = FakeModel()
    A.annotate(second, labels_conn, ai_conn, "practice", limit=1)
    assert second.retries[0] == ("not json", A.REPAIRS["prompt-v3"].format(problem="the reply is not JSON"))
    assert [a["outcome"] for a in attempts(ai_conn)] == ["invalid_json", "ok"]


def test_missing_evidence_twice_leaves_the_filing_without_an_answer_and_the_run_goes_on(conns):
    labels_conn, ai_conn = conns
    bad = lambda user, n: answer(user, evidence_quote="a sentence that is not in the filing")  # noqa: E731
    result = A.annotate(FakeModel(bad), labels_conn, ai_conn, "practice", limit=3)
    assert result.outcomes == {"missing_evidence": 3} and result.asked == 3
    assert [a["outcome"] for a in attempts(ai_conn)] == ["missing_evidence"] * 6
    assert all(a["problem"] == "the quote is not in the filing's text word for word" for a in attempts(ai_conn))
    assert P.suggestions(ai_conn) == {} and len(P.unanswered(ai_conn)) == 3
    again = A.annotate(FakeModel(), labels_conn, ai_conn, "practice", limit=3)       # out of attempts: not asked again
    assert again.asked == 3 and set(P.unanswered(ai_conn)) == set(split_ids(labels_conn, "practice")[:3])


@pytest.mark.parametrize("kind", ["timeout", "http_error", "truncated", "bad_reply"])
def test_a_failed_inference_is_recorded_retried_and_does_not_stop_the_run(conns, kind):
    labels_conn, ai_conn = conns
    model = FakeModel(lambda user, n: M.InferenceError(kind, f"{kind} happened") if n <= 2 else answer(user))
    result = A.annotate(model, labels_conn, ai_conn, "practice", limit=2)
    assert result.outcomes == {"failed_inference": 1, "ok": 1} and result.stopped is None
    first = attempts(ai_conn)[:2]
    assert [a["outcome"] for a in first] == ["failed_inference"] * 2
    assert first[0]["problem"].startswith(f"{kind}:") and first[0]["raw_output"] is None
    assert model.retries[:2] == [None, None]                             # a model error: the same question again


@pytest.mark.parametrize("kind", ["not_running", "model_missing"])
def test_a_missing_model_stops_the_run_and_records_nothing(conns, kind):
    labels_conn, ai_conn = conns
    with pytest.raises(A.AnnotateError, match="gone"):
        A.annotate(FakeModel(info_error=M.InferenceError(kind, "gone")), labels_conn, ai_conn, "practice")
    model = FakeModel(lambda user, n: answer(user) if n == 1 else M.InferenceError(kind, "gone mid-run"))
    result = A.annotate(model, labels_conn, ai_conn, "practice")
    assert result.stopped == "gone mid-run" and result.asked == 1
    assert [a["outcome"] for a in attempts(ai_conn)] == ["ok"]                        # nothing made up for the rest


def test_a_crash_in_the_middle_resumes_where_it_stopped(conns):
    labels_conn, ai_conn = conns

    def crash(user, n):
        if n == 4:
            raise KeyboardInterrupt
        return answer(user)
    with pytest.raises(KeyboardInterrupt):
        A.annotate(FakeModel(crash), labels_conn, ai_conn, "practice")
    assert len(attempts(ai_conn)) == 3
    result = A.annotate(FakeModel(), labels_conn, ai_conn, "practice")
    assert result.done_before == 3 and result.remaining == 0
    assert len(attempts(ai_conn)) == len(split_ids(labels_conn, "practice"))


# ------------------------------------------------------------------ duplicate processing, enforced by the database
def test_the_database_refuses_a_second_answer_or_a_third_attempt(conns):
    labels_conn, ai_conn = conns
    A.annotate(FakeModel(), labels_conn, ai_conn, "practice", limit=1)
    a = attempts(ai_conn)[0]
    ok = {"importance": "low", "event_category": "Other", "potential_direction": "Neutral", "explanation": "x",
          "evidence_quote": "", "confidence": "Low", "missing_information": []}
    with pytest.raises(P.DuplicateAnswer):
        P.record_attempt(ai_conn, a["run_id"], a["announcement_id"], "h", "ok", answer=ok)
    with pytest.raises(sqlite3.IntegrityError):              # even bypassing the code: one answer per filing per run
        ai_conn.execute("INSERT INTO attempts (run_id, announcement_id, text_sha256, attempt_no, outcome, importance, "
                        "created_at) VALUES (?, ?, 'h', 2, 'ok', 'low', 'now')", (a["run_id"], a["announcement_id"]))
    other = split_ids(labels_conn, "practice")[1]
    for _ in range(P.MAX_ATTEMPTS):
        P.record_attempt(ai_conn, a["run_id"], other, "h", "invalid_json", raw_output="x")
    with pytest.raises(P.DuplicateAnswer):
        P.record_attempt(ai_conn, a["run_id"], other, "h", "invalid_json", raw_output="x")
    with pytest.raises(sqlite3.IntegrityError):
        ai_conn.execute("INSERT INTO attempts (run_id, announcement_id, text_sha256, attempt_no, outcome, created_at) "
                        "VALUES (?, ?, 'h', 3, 'invalid_json', 'now')", (a["run_id"], other))


def test_attempts_and_runs_are_append_only(conns):
    labels_conn, ai_conn = conns
    A.annotate(FakeModel(), labels_conn, ai_conn, "practice", limit=1)
    for sql in ("UPDATE attempts SET importance='low'", "DELETE FROM attempts", "UPDATE runs SET model='x'",
                "DELETE FROM runs"):
        with pytest.raises(sqlite3.IntegrityError):
            ai_conn.execute(sql)


def test_a_second_runner_at_the_same_time_is_refused(conns, tmp_path):
    labels_conn, ai_conn = conns
    entered, release, errors = threading.Event(), threading.Event(), []

    def slow(user, n):
        entered.set()
        release.wait(5)
        return answer(user)

    def first():
        c1 = P.connect()
        l1 = A.open_labels_readonly(tmp_path / "labels.db")
        try:
            A.annotate(FakeModel(slow), l1, c1, "practice", limit=1)
        except Exception as exc:          # pragma: no cover - reported below
            errors.append(exc)
        finally:
            c1.close()
            l1.close()
    t = threading.Thread(target=first)
    t.start()
    assert entered.wait(5)
    with pytest.raises(P.PredictionsError, match="another AI run"):
        A.annotate(FakeModel(), labels_conn, ai_conn, "practice", limit=1)
    release.set()
    t.join(5)
    assert not errors and len(attempts(ai_conn)) == 1


def test_another_model_or_prompt_is_a_separate_run(conns, monkeypatch):
    labels_conn, ai_conn = conns
    a = A.annotate(FakeModel(), labels_conn, ai_conn, "practice", limit=2)
    b = A.annotate(FakeModel(name="stand-in:8b", digest="sha256:other"), labels_conn, ai_conn, "practice", limit=2)
    monkeypatch.setattr(A, "PROMPT_VERSION", "prompt-v1")
    c = A.annotate(FakeModel(), labels_conn, ai_conn, "practice", limit=2)
    assert len({a.run_id, b.run_id, c.run_id}) == 3 and b.asked == c.asked == 2


def test_an_older_prompt_can_be_run_on_purpose_as_its_own_run(conns):
    labels_conn, ai_conn = conns
    model = FakeModel()
    old = A.annotate(model, labels_conn, ai_conn, "practice", limit=2, prompt_version="prompt-v1")
    new = A.annotate(model, labels_conn, ai_conn, "practice", limit=2)
    assert old.run_id != new.run_id and new.asked == 2
    assert [c[0] for c in model.calls] == [A.system_prompt("prompt-v1")] * 2 + [A.system_prompt("prompt-v4")] * 2
    runs = {r["id"]: r for r in P.runs(ai_conn)}
    assert (runs[old.run_id]["prompt_version"], runs[new.run_id]["prompt_version"]) == ("prompt-v1", "prompt-v4")
    assert runs[old.run_id]["prompt_sha256"] == A.prompt_sha256("prompt-v1")
    with pytest.raises(A.AnnotateError, match="unknown prompt"):
        A.annotate(model, labels_conn, ai_conn, "practice", prompt_version="prompt-v9")


def test_each_version_of_the_answer_checks_is_its_own_run_and_decides_its_answers(conns):
    labels_conn, ai_conn = conns

    def joined(user, n):                      # the right quote with one harmless space left out (not inside a number)
        t = filing_text(user)[:30]
        i = next(k for k, ch in enumerate(t) if ch == " " and not (t[k - 1:k].isdigit() and t[k + 1:k + 2].isdigit()))
        return answer(user, evidence_quote=t[:i] + t[i + 1:])
    old = A.annotate(FakeModel(joined), labels_conn, ai_conn, "practice", limit=2, output_version="output-v1")
    new = A.annotate(FakeModel(joined), labels_conn, ai_conn, "practice", limit=2)
    assert old.run_id != new.run_id
    assert old.outcomes == {"missing_evidence": 2} and new.outcomes == {"ok": 2}
    runs = {r["id"]: r for r in P.runs(ai_conn)}
    assert (runs[old.run_id]["output_version"], runs[new.run_id]["output_version"]) == ("output-v1", "output-v2")
    assert runs[old.run_id]["prompt_version"] == runs[new.run_id]["prompt_version"] == A.PROMPT_VERSION
    assert runs[old.run_id]["prompt_sha256"] == A.prompt_sha256(A.PROMPT_VERSION, "output-v1")
    assert runs[new.run_id]["prompt_sha256"] == A.prompt_sha256()
    with pytest.raises(A.AnnotateError, match="unknown answer checks"):
        A.annotate(FakeModel(), labels_conn, ai_conn, "practice", output_version="output-v9")


# ------------------------------------------------------------------ practice before test
def test_test_filings_wait_for_a_full_practice_run_with_the_same_setup(conns, monkeypatch):
    labels_conn, ai_conn = conns
    with pytest.raises(A.AnnotateError, match="practice"):
        A.annotate(FakeModel(), labels_conn, ai_conn, "test")
    A.annotate(FakeModel(), labels_conn, ai_conn, "practice", limit=5)
    with pytest.raises(A.AnnotateError, match="practice"):                # five is not a full practice run
        A.annotate(FakeModel(), labels_conn, ai_conn, "test")
    A.annotate(FakeModel(), labels_conn, ai_conn, "practice")
    with pytest.raises(A.AnnotateError, match="practice"):                # another model has not practised
        A.annotate(FakeModel(digest="sha256:other"), labels_conn, ai_conn, "test")
    result = A.annotate(FakeModel(), labels_conn, ai_conn, "test")
    assert result.asked == len(split_ids(labels_conn, "test")) and result.remaining == 0
    monkeypatch.setattr(A, "PROMPT_VERSION", "prompt-v1")                 # a changed prompt must practise again
    with pytest.raises(A.AnnotateError, match="practice"):
        A.annotate(FakeModel(), labels_conn, ai_conn, "test")


def test_changed_answer_checks_must_practise_again_before_the_test_filings(conns):
    labels_conn, ai_conn = conns
    A.annotate(FakeModel(), labels_conn, ai_conn, "practice", output_version="output-v1")
    with pytest.raises(A.AnnotateError, match="answer checks"):
        A.annotate(FakeModel(), labels_conn, ai_conn, "test")
    assert A.annotate(FakeModel(), labels_conn, ai_conn, "test", output_version="output-v1").remaining == 0


# ------------------------------------------------------------------ files kept apart
def test_the_files_refuse_each_other(sampled, main_db, tmp_path):
    main_before = database_fingerprint(main_db)
    labels_before = sha(sampled)
    for wrong in (sampled, main_db):
        with pytest.raises(P.PredictionsError, match="refused"):
            P.connect(wrong)
    ai = P.connect(tmp_path / "ai.db", create=True)
    ai.close()
    with pytest.raises(L.LabelsError, match="refused"):
        L.connect(tmp_path / "ai.db")
    with pytest.raises(A.AnnotateError, match="refused"):
        A.open_labels_readonly(tmp_path / "ai.db")
    assert sha(sampled) == labels_before and database_fingerprint(main_db) == main_before


def test_the_labels_file_is_opened_read_only(sampled):
    conn = A.open_labels_readonly(sampled)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("INSERT INTO labels (announcement_id, importance, guide_version, labelled_at) "
                     "SELECT announcement_id, 'high', 'g', 'now' FROM sample LIMIT 1")
    conn.close()


def test_no_sample_means_no_run(tmp_path):
    with pytest.raises(A.AnnotateError, match="draw the filings"):
        A.open_labels_readonly(tmp_path / "missing.db")


def test_the_rules_baseline_is_unchanged():
    """rules-v1 is frozen: its rules, default and version are pinned by this fingerprint."""
    body = repr((R.RULES_VERSION, R.DEFAULT, R.RULES))
    assert hashlib.sha256(body.encode()).hexdigest() == RULES_V1_FINGERPRINT


RULES_V1_FINGERPRINT = "5b8ac18b23e4d7474fcd38c2c49ff16ce270c4a9cdaafd3e88bea14d13b73ccd"


# ------------------------------------------------------------------ the Terminal commands
def test_cli_ai_run_status_and_score(sampled, monkeypatch, capsys):
    monkeypatch.setattr(M, "make_model", lambda name=M.DEFAULT_MODEL, provider="ollama": FakeModel(name=name))
    assert cli.main(["ai", "status"]) == 1                                   # no AI file yet
    assert "no AI predictions yet" in capsys.readouterr().err
    assert cli.main(["ai", "run", "--split", "practice", "--limit", "5"]) == 0
    out = capsys.readouterr().out
    assert out.count("accepted") >= 5 and "Still to do: 15" in out
    assert cli.main(["ai", "run", "--split", "test"]) == 1
    assert "practice" in capsys.readouterr().err
    assert cli.main(["ai", "status"]) == 0
    out = capsys.readouterr().out
    assert f"practice, {M.DEFAULT_MODEL} (stand-in" in out and "prompt-v4, output-v2: 5 filings" in out
    assert cli.main(["ai", "check", "--prompt", "prompt-v3", "--output", "output-v1"]) == 0
    assert "answer checks output-v1 (a832e5aeca33)" in capsys.readouterr().out
    assert cli.main(["ai", "score"]) == 0
    out = capsys.readouterr().out
    assert "not accuracy" in out and "Not measured yet" in out
    assert cli.main(["ai", "run", "--split", "practice", "--limit", "0"]) == 1


def test_cli_ai_check_reports_a_missing_ollama_plainly(capsys):
    assert cli.main(["ai", "check"]) == 1                                    # CATALYSTIQ_OLLAMA_URL: nothing listens
    assert "open the Ollama app" in capsys.readouterr().err


def test_cli_refuses_cloud_models(sampled, capsys):
    assert cli.main(["ai", "run", "--split", "practice", "--model", "gpt-oss:120b-cloud"]) == 1
    assert "not a local model" in capsys.readouterr().err
