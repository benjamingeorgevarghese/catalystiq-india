"""Filing importance from the Terminal.

    python3 -m catalystiq.importance sample     # draw the fixed sample to label (once)
    python3 -m catalystiq.importance --sample sample-v1 status   # any command, for another sample
    python3 -m catalystiq.importance status     # how many are labelled so far
    python3 -m catalystiq.importance score      # rules baseline against your labels (test filings)
    python3 -m catalystiq.importance score --split practice     # or: all

AI suggestions from a model on this Mac (Ollama; nothing is downloaded, nothing leaves the Mac):

    python3 -m catalystiq.importance ai check                          # is the model there?
    python3 -m catalystiq.importance ai run --split practice --limit 5 # try five practice filings
    python3 -m catalystiq.importance ai run --split practice           # all 100 practice filings
    python3 -m catalystiq.importance ai run --split test               # the 200 test filings, after practice
    python3 -m catalystiq.importance ai status                         # runs and outcomes
    python3 -m catalystiq.importance ai score                          # agreement vs checks vs accuracy
    python3 -m catalystiq.importance ai score --run 6                  # one set-up, when several have run
    (--model NAME switches the model, default qwen3:4b-instruct-2507-q4_K_M; --prompt picks a prompt version,
     --output the version of the answer checks)

Labelling and checking happen in the viewer: python3 -m catalystiq.viewer, then "Label filings" (blind) or
"Review AI suggestions". The main database is only read. Labels live in data/labels.db (override with
--labels-db); AI answers and your checks of them live in data/ai_predictions.db (override with --ai-db).

Exit codes: 0 ok, 1 refused or not possible (the message says why).
"""
from __future__ import annotations

import argparse
import sys

from catalystiq import config
from catalystiq.importance import annotate as A
from catalystiq.importance import labels as L
from catalystiq.importance import models as M
from catalystiq.importance import predictions as P
from catalystiq.importance import review as V
from catalystiq.importance import rules as R
from catalystiq.importance import sample as S
from catalystiq.importance import score as SC


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python3 -m catalystiq.importance",
                                description="Answer key and scorecard for the filing-importance classifier.")
    p.add_argument("--db", default=str(config.DB_PATH), help="main database, read only (default data/catalystiq.db)")
    p.add_argument("--sample", choices=list(L.SAMPLES), default=L.CURRENT_SAMPLE,
                   help=f"which fixed sample (default {L.CURRENT_SAMPLE}); each has its own labels file")
    p.add_argument("--labels-db", help="labels database (default: the sample's own file in data/)")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("sample", help="draw the fixed sample of filings to label (once)")
    sub.add_parser("status", help="labelling progress")
    sc = sub.add_parser("score", help="score the rules baseline against your labels")
    sc.add_argument("--split", choices=("test", "practice", "all"), default="test")
    p.add_argument("--ai-db", help="AI predictions database (default data/ai_predictions.db)")
    ai = sub.add_parser("ai", help="AI suggestions from a model on this Mac").add_subparsers(dest="ai_command",
                                                                                            required=True)
    for name, about in (("check", "is the model on this Mac and answering? (downloads nothing)"),
                        ("run", "ask the model about the sampled filings (resumable)")):
        c = ai.add_parser(name, help=about)
        c.add_argument("--model", default=M.DEFAULT_MODEL, help=f"local model name (default {M.DEFAULT_MODEL})")
        c.add_argument("--prompt", choices=list(A.PROMPTS), default=A.PROMPT_VERSION,
                       help=f"prompt version (default {A.PROMPT_VERSION})")
        c.add_argument("--output", choices=list(A.OUTPUT_VERSIONS), default=A.OUTPUT_VERSION,
                       help=f"version of the answer checks (default {A.OUTPUT_VERSION})")
    run = ai.choices["run"]
    run.add_argument("--split", choices=("practice", "test"), required=True)
    run.add_argument("--limit", type=int, help="ask about at most this many filings now (e.g. 5 for a first try)")
    ai.add_parser("status", help="AI runs and their outcomes")
    score_cmd = ai.add_parser("score", help="agreement, your checks and reference accuracy, kept apart")
    score_cmd.add_argument("--run", type=int, help="score the set-up this run belongs to (see: ai status); "
                                                   "needed once more than one set-up has run on the sample")
    return p.parse_args(argv)


def ai_check_text(model, prompt_version: str = A.PROMPT_VERSION, output_version: str = A.OUTPUT_VERSION) -> str:
    info = model.info()
    return (f"Model {info.name} is on this Mac ({info.provider} {info.runtime_version}, digest {info.digest[:12]}).\n"
            f"Prompt {prompt_version}, answer checks {output_version} "
            f"({A.prompt_sha256(prompt_version, output_version)[:12]}), settings {info.settings}.\n"
            "Next: python3 -m catalystiq.importance ai run --split practice --limit 5")


def _progress_line(row, outcome, ai_conn, run_id) -> None:
    s = ai_conn.execute("SELECT importance, seconds FROM attempts WHERE run_id = ? AND announcement_id = ? "
                        "ORDER BY id DESC LIMIT 1", (run_id, row["announcement_id"])).fetchone()
    level = L.CHOICE_NAMES.get(s["importance"], "") if s and s["importance"] else ""
    took = f"{s['seconds']:.1f} s" if s and s["seconds"] is not None else ""
    print(f"  filing {row['position']:>3}  {P.OUTCOME_NAMES[outcome]:<22}{level:<11}{took}", flush=True)


def ai_run_text(result) -> str:
    asked = ", ".join(f"{P.OUTCOME_NAMES[o]} {n}" for o, n in sorted(result.outcomes.items())) or "none"
    lines = [f"Run {result.run_id} ({result.split}): asked about {result.asked} filing(s) now: {asked}.",
             f"Done earlier: {result.done_before}. Still to do: {result.remaining}."]
    if result.stopped:
        lines.append(f"Stopped early: {result.stopped}")
    return "\n".join(lines)


def ai_status_text(ai_conn) -> str:
    runs = P.runs(ai_conn)
    if not runs:
        return "No AI runs yet."
    lines = []
    for r in runs:
        counts = P.outcome_counts(ai_conn, r["id"])
        outcome = ", ".join(f"{P.OUTCOME_NAMES[o]} {n}" for o, n in counts.items() if n)
        lines.append(f"Run {r['id']}: {r['split']}, {r['model']} ({r['provider']} {r['runtime_version']}), "
                     f"{r['prompt_version']}, {r['output_version']}: {r['filings']} filings, {outcome or 'nothing yet'}")
    reviews = P.current_reviews(ai_conn)
    lines.append(f"Checked by you: {len(reviews)} filing(s).")
    return "\n".join(lines)


def status_text(conn) -> str:
    pr = L.progress(conn)
    counts = ", ".join(f"{L.CHOICE_NAMES[c]} {pr['counts'][c]}" for c in L.CHOICES)
    return (f"Sample: {pr['total']} filings ({pr['test']} test, {pr['practice']} practice)\n"
            f"Labelled: {pr['labelled']} of {pr['total']}" + (f"  ({counts})" if pr["labelled"] else ""))


def score_text(conn, split: str) -> str:
    rows = [r for r in L.sample_rows(conn) if split == "all" or r["split"] == split]
    labels = L.current_labels(conn)
    gold = {r["announcement_id"]: labels[r["announcement_id"]] for r in rows if r["announcement_id"] in labels}
    predicted = R.predict_all(rows)
    parts = [SC.format_score(f"Rules baseline ({R.RULES_VERSION}), {split} filings", SC.score(gold, predicted))]
    real_mix = {i: g for i, g in gold.items() if any(r["announcement_id"] == i and r["stratum"] == "random" for r in rows)}
    parts.append(SC.format_score("Same, random half only (the real day-to-day mix)", SC.score(real_mix, predicted)))
    return "\n\n".join(parts)


def _scored_setup(ai_conn, sample: str, run: int | None) -> dict | None:
    """The one set-up to score. Refuses to mix the answers of several."""
    found = P.setups(ai_conn, sample)
    if run is not None:
        chosen = next((s for s in found if run in s["run_ids"]), None)
        if chosen is None:
            raise A.AnnotateError(f"run {run} is not a run on {sample}; see: ai status")
        return chosen
    if len(found) > 1:
        choices = "".join(f"\n  --run {s['run_ids'][0]}   {P.setup_label(s)}" for s in found)
        raise A.AnnotateError(f"{len(found)} set-ups have run on {sample}; choose one:{choices}")
    return found[0] if found else None


def ai_main(args) -> int:
    if args.ai_command == "check":
        print(ai_check_text(M.make_model(args.model), args.prompt, args.output))
        return 0
    if args.ai_command == "run":
        if args.limit is not None and args.limit < 1:
            raise A.AnnotateError("--limit must be 1 or more")
        labels_conn = A.open_labels_readonly(args.labels_db, args.sample)
        try:
            ai_conn = P.connect(args.ai_db, create=True)
            try:
                result = A.annotate(M.make_model(args.model), labels_conn, ai_conn, args.split, limit=args.limit,
                                    on_filing=_progress_line, prompt_version=args.prompt,
                                    output_version=args.output)
            finally:
                ai_conn.close()
        finally:
            labels_conn.close()
        print(ai_run_text(result))
        return 1 if result.stopped else 0
    ai_conn = P.connect(args.ai_db)
    try:
        if args.ai_command == "status":
            print(ai_status_text(ai_conn))
            return 0
        setup = _scored_setup(ai_conn, args.sample, args.run)
        run_ids = setup["run_ids"] if setup else []
        labels_conn = A.open_labels_readonly(args.labels_db, args.sample)
        try:
            rows = [dict(r) for r in labels_conn.execute("SELECT * FROM sample ORDER BY position")]
            blind = V.independent_labels(labels_conn, P.first_reviewed_at(ai_conn))
        finally:
            labels_conn.close()
        if setup:
            print(f"Set-up: {P.setup_label(setup)}")
        print(V.format_scorecard(V.scorecard(rows, P.suggestions(ai_conn, run_ids),
                                             P.current_reviews(ai_conn, run_ids), blind)))
        return 0
    finally:
        ai_conn.close()


def main(argv: list[str] | None = None) -> int:
    args = parse(argv)
    try:
        if args.command == "ai":
            return ai_main(args)
        if args.command == "sample":
            main_conn = S.open_main_readonly(args.db)
            try:
                conn = L.connect(args.labels_db or L.labels_db_path(args.sample), create=True)
                try:
                    n = S.draw_sample(main_conn, conn, version=args.sample)
                finally:
                    conn.close()
            finally:
                main_conn.close()
            print(f"Drew {n} filings ({args.sample}) into {args.labels_db or L.labels_db_path(args.sample)}. "
                  "Label them in the viewer: Label filings.")
            return 0
        conn = L.connect(args.labels_db or L.labels_db_path(args.sample))
        try:
            print(status_text(conn) if args.command == "status" else score_text(conn, args.split))
        finally:
            conn.close()
        return 0
    except (L.LabelsError, P.PredictionsError, A.AnnotateError, M.InferenceError) as exc:
        print(f"Not done: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
