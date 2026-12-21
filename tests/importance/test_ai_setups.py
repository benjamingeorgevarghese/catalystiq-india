"""Several candidates on one sample: the review page and the scorecard take one set-up at a time."""
from catalystiq.importance import __main__ as cli
from catalystiq.importance import annotate as A
from catalystiq.importance import predictions as P
from tests.importance.fakes import FakeModel, answer
from tests.importance.test_ai_review_page import button, open_page, page_html


def run(sampled, name, split="practice", importance="High", limit=None):
    labels_conn, ai_conn = A.open_labels_readonly(sampled), P.connect(create=True)
    model = FakeModel(lambda user, n: answer(user, importance=importance), name=name, digest=f"sha256:{name}")
    result = A.annotate(model, labels_conn, ai_conn, split, limit=limit)
    labels_conn.close()
    ai_conn.close()
    return result.run_id


def test_a_set_up_covers_its_practice_and_test_runs(sampled):
    first = run(sampled, "a:4b")
    test_run = run(sampled, "a:4b", split="test", limit=2)
    other = run(sampled, "b:8b", importance="Low", limit=3)
    conn = P.connect()
    found = P.setups(conn, "sample-v1")
    assert [s["run_ids"] for s in found] == [[first, test_run], [other]]
    assert len(P.suggestions(conn, found[0]["run_ids"])) == 22
    assert {s["importance"] for s in P.suggestions(conn, found[1]["run_ids"]).values()} == {"low"}
    assert len(P.suggestions(conn)) == 22                       # no filter: newest answer per filing, as before
    conn.close()


def test_checks_stay_with_the_set_up_and_keep_it_selected(sampled):
    first = run(sampled, "a:4b", limit=2)
    second = run(sampled, "b:8b", importance="Low", limit=2)
    conn = P.connect()
    assert P.default_setup(conn, "sample-v1")["run_ids"] == [second]        # nothing checked: the newest
    seen = next(iter(P.suggestions(conn, [first]).values()))
    P.record_review(conn, seen["announcement_id"], "high", seen)
    assert P.default_setup(conn, "sample-v1")["run_ids"] == [first]
    assert set(P.current_reviews(conn, [first])) == {seen["announcement_id"]}
    assert P.current_reviews(conn, [second]) == {}                          # its answer is still unchecked
    assert set(P.first_reviewed_at(conn)) == {seen["announcement_id"]}
    conn.close()


def test_the_page_shows_one_set_up_and_can_switch(main_db, sampled, monkeypatch):
    first = run(sampled, "a:4b")
    second = run(sampled, "b:8b", importance="Low", limit=3)
    at = open_page(main_db, monkeypatch)
    assert not at.exception, at.exception
    assert "<b>3</b> of 60 have an AI suggestion" in page_html(at)
    at.radio(key="rev-setup-sample-v1").set_value(first).run()
    assert not at.exception, at.exception
    assert "<b>20</b> of 60 have an AI suggestion" in page_html(at)
    button(at, "rev-choice-high").click().run()
    assert at.radio(key="rev-setup-sample-v1").value == first
    assert "<b>1</b> checked by you" in page_html(at)
    at.radio(key="rev-setup-sample-v1").set_value(second).run()
    assert "<b>0</b> checked by you" in page_html(at)


def test_score_refuses_to_mix_set_ups(sampled, capsys):
    first = run(sampled, "a:4b")
    run(sampled, "b:8b", importance="Low", limit=3)
    assert cli.main(["--sample", "sample-v1", "ai", "score"]) == 1
    assert "2 set-ups have run on sample-v1" in capsys.readouterr().err
    assert cli.main(["--sample", "sample-v1", "ai", "score", "--run", str(first)]) == 0
    out = capsys.readouterr().out
    assert "Set-up: a:4b" in out and "AI suggestions: 20 of 60" in out
    assert cli.main(["--sample", "sample-v1", "ai", "score", "--run", "99"]) == 1
