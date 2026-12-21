"""Review AI suggestions: a local AI model's provisional answer for each sampled filing, flagged ones first.

The person keeps or changes each suggestion. Checks are stored apart from the AI's answers and apart from the
blind labels (data/labels.db), and an unchecked suggestion is always shown as unchecked. The model's reading of
direction is stored for research but not shown here: it is unverified and this viewer shows facts, not advice.
"""
from __future__ import annotations

import sqlite3

import streamlit as st

from catalystiq.importance import annotate as A
from catalystiq.importance import labels as L
from catalystiq.importance import predictions as P
from catalystiq.importance import review as V
from catalystiq.importance import sample as S
from catalystiq.viewer import samples, ui

STYLE = """<style>
.rev-company{font-size:21px;line-height:1.25;font-weight:750;letter-spacing:-.01em;color:var(--ciq-ink)}
.rev-meta{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:8px;font-size:12.5px;color:var(--ciq-ink-3)}
.rev-text{margin-top:14px;padding:16px 18px;border-radius:14px;background:var(--ciq-surface-2);
  border:1px solid var(--ciq-line);font-size:15px;line-height:1.65;color:var(--ciq-ink);white-space:pre-wrap;
  overflow-wrap:anywhere}
.rev-text mark{background:#FFE9A8;color:inherit;border-radius:4px;padding:0 2px}
.rev-ai{margin-top:14px;padding:14px 16px;border-radius:14px;border:1px dashed #8C9AB0;background:var(--ciq-surface)}
.rev-ai-top{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;font-size:14px;color:var(--ciq-ink-2)}
.rev-ai-top b{color:var(--ciq-ink);font-size:16px}
.rev-ai p{margin:8px 0 0;font-size:14px;line-height:1.55;color:var(--ciq-ink)}
.rev-ai ul{margin:6px 0 0 18px;padding:0;font-size:13px;color:var(--ciq-ink-2)}
.rev-model{margin-top:8px;font-size:11.5px;color:var(--ciq-ink-3)}
.rev-badge{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:700}
.rev-unchecked{background:#FFF4DB;color:#8A5A00;border:1px solid #F1C66A}
.rev-checked{background:#E3F5EA;color:#1D6B3C;border:1px solid #9AD3AE}
.rev-was{margin-top:12px;font-size:13px;color:var(--ciq-ink-2)}.rev-was b{color:var(--ciq-ink)}
[class*="st-key-rev-choice-"] button{width:100%;min-height:52px;border-radius:14px;font-weight:700;font-size:15px}
.st-key-rev-choice-high button{border:2px solid #DC3C3D}
.st-key-rev-choice-medium button{border:2px solid #C27C00}
.st-key-rev-choice-low button{border:2px solid #46536A}
.st-key-rev-choice-unclear button{border:2px dashed #8C9AB0}
[class*="st-key-rev-choice-"] button[kind="primary"]{color:#fff}
.st-key-rev-choice-high button[kind="primary"]{background:#DC3C3D}
.st-key-rev-choice-medium button[kind="primary"]{background:#C27C00}
.st-key-rev-choice-low button[kind="primary"]{background:#46536A}
.st-key-rev-choice-unclear button[kind="primary"]{background:#8C9AB0}
.rev-progress{display:flex;flex-wrap:wrap;align-items:center;gap:8px 18px;padding:14px 18px;border-radius:16px;
  background:var(--ciq-surface);border:1px solid var(--ciq-line);box-shadow:0 10px 28px rgba(15,27,45,.06);
  font-size:13.5px;color:var(--ciq-ink-2)}
.rev-progress b{color:var(--ciq-ink);font-weight:750}
.rev-tiers{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}
.rev-tiers div{padding:14px 16px;border-radius:14px;background:var(--ciq-surface-2);border:1px solid var(--ciq-line);
  font-size:13px;line-height:1.55;color:var(--ciq-ink-2)}
.rev-tiers b{display:block;font-size:14px;color:var(--ciq-ink)}
.rev-tiers .rev-big{display:block;margin:6px 0 4px;font-size:22px;font-weight:750;color:var(--ciq-ink)}
</style>"""

FILTERS = {"Flagged for you": "flagged", "Not checked": "unchecked", "Checked by you": "checked", "All": "all"}


def _draw(version: str) -> None:
    try:
        ready = S.ready_on(version)
        if ready and S.today() < ready:
            raise L.LabelsError(f"{version} can be drawn from {ready.isoformat()}, once its days are complete")
        main = S.open_main_readonly(ui.db_path())
        try:
            conn = L.connect(L.labels_db_path(version), create=True)
            try:
                S.draw_sample(main, conn, version=version)
            finally:
                conn.close()
        finally:
            main.close()
        st.session_state.pop("rev-error", None)
    except L.LabelsError as exc:
        st.session_state["rev-error"] = str(exc)


def _check(ann_id: int, choice: str, suggestion: dict | None, next_id: int | None, guide: str) -> None:
    try:
        conn = P.connect()
        try:
            P.record_review(conn, ann_id, choice, suggestion, guide_version=guide)
        finally:
            conn.close()
        st.session_state.pop("rev-error", None)
        if next_id is not None:
            st.session_state["rev-id"] = next_id
    except (P.PredictionsError, sqlite3.DatabaseError) as exc:
        st.session_state["rev-error"] = str(exc)


def _go(ann_id: int) -> None:
    st.session_state["rev-id"] = ann_id


def _footer() -> None:
    st.html('<div class="ciq-foot">AI suggestions are unchecked until you check them. Your checks are saved in '
            'data/ai_predictions.db, apart from the AI\'s answers and from your blind labels. NSE data and '
            'data/labels.db are only read here. Research use only, not investment advice.</div>')


def _text_with_quote(text: str, quote: str) -> str:
    if quote and quote in text:
        before, _, after = text.partition(quote)
        return f"{ui.esc(before)}<mark>{ui.esc(quote)}</mark>{ui.esc(after)}"
    return ui.esc(text)


st.html(STYLE)
ui.header("Review AI suggestions", "A model on this Mac suggests how much each sampled filing matters, with its "
          "reason and a quote. Check the flagged ones first; keep or change its answer.", eyebrow="Evaluation")

version = samples.pick()
if st.session_state.get("rev-sample") != version:
    st.session_state["rev-sample"] = version
    st.session_state.pop("rev-id", None)

if st.session_state.get("rev-error"):
    st.html(ui.callout("critical", f"<b>Not done.</b> {ui.esc(st.session_state['rev-error'])}"))

labels_path = L.labels_db_path(version)
rows, blind_conn = [], None
if labels_path.exists():
    try:
        blind_conn = A.open_labels_readonly(labels_path)
        rows = [dict(r) for r in blind_conn.execute("SELECT * FROM sample ORDER BY position")]
    except (A.AnnotateError, sqlite3.DatabaseError) as exc:
        st.html(ui.callout("critical", f"<b>Cannot use the labels file.</b> {ui.esc(exc)}"))
        _footer()
        st.stop()

if not rows:
    if blind_conn:
        blind_conn.close()
    with st.container(key="card-rev-start"):
        st.html(ui.card_header("First, draw the filings", "once, then fixed"))
        st.html(f'<p class="ciq-p">The AI works on a fixed sample of <b>{S.RANDOM_SIZE + S.SPREAD_SIZE}</b> company '
                'announcements, the same ones the Label filings page uses. Drawing them reads NSE data only and '
                f'saves the sample in data/{ui.esc(L.SAMPLES[version].file)}.</p>')
        st.button("Draw the filings", key="rev-draw", type="primary", icon=":material/playlist_add:", on_click=_draw,
                  args=(version,))
    _footer()
    st.stop()

ai_path = P.ai_db_path()
suggestions, reviews, unanswered, first_reviewed = {}, {}, set(), {}
setups, run_ids = [], []
if ai_path.exists():
    try:
        ai_conn = P.connect(ai_path)
        try:
            setups = P.setups(ai_conn, version)
            if setups:                                      # one set-up at a time, never a mixture
                key = f"rev-setup-{version}"
                by_first = {s["run_ids"][0]: s for s in setups}
                if st.session_state.get(key) not in by_first:
                    st.session_state[key] = P.default_setup(ai_conn, version)["run_ids"][0]
                if len(setups) > 1:
                    st.radio("AI set-up", list(by_first), key=key, format_func=lambda i: P.setup_label(by_first[i]))
                run_ids = by_first[st.session_state[key]]["run_ids"]
            suggestions, reviews = P.suggestions(ai_conn, run_ids), P.current_reviews(ai_conn, run_ids)
            # Every check counts here, whatever the set-up: once any answer was seen, a later label is not blind.
            unanswered, first_reviewed = P.unanswered(ai_conn, run_ids), P.first_reviewed_at(ai_conn)
        finally:
            ai_conn.close()
    except P.PredictionsError as exc:
        blind_conn.close()
        st.html(ui.callout("critical", f"<b>Cannot use the AI predictions file.</b> {ui.esc(exc)}"))
        _footer()
        st.stop()
ids = {r["announcement_id"] for r in rows}                  # only this sample's filings
suggestions = {i: v for i, v in suggestions.items() if i in ids}
reviews = {i: v for i, v in reviews.items() if i in ids}
unanswered = {i for i in unanswered if i in ids}
blind = V.independent_labels(blind_conn, first_reviewed)
blind_conn.close()

if not suggestions and not unanswered:
    with st.container(key="card-rev-empty"):
        st.html(ui.card_header("No AI suggestions yet", "the model runs in the Terminal"))
        st.html('<p class="ciq-p">The AI runs on this Mac with Ollama. Nothing is downloaded by this program and no '
                'filing leaves the Mac. First check the model is there, then try five practice filings:</p>')
        st.code("python3 -m catalystiq.importance ai check\n"
                "python3 -m catalystiq.importance ai run --split practice --limit 5", language="bash")
    _footer()
    st.stop()

items = V.queue(rows, suggestions, reviews, unanswered)
total = len(rows)
flagged = [it for it in items if it["flags"] and it["review"] is None]
st.html('<div class="rev-progress">'
        f'<span><b>{len(suggestions)}</b> of {total} have an AI suggestion</span>'
        f'<span><b>{len(flagged)}</b> flagged, not yet checked</span>'
        f'<span><b>{len(reviews)}</b> checked by you</span></div>')

choice = st.radio("Show", list(FILTERS), horizontal=True, key="rev-filter", label_visibility="collapsed")
mode = FILTERS[choice]
shown = [it for it in items if (it["suggestion"] is not None or it["flags"]) and (
    mode == "all" or (mode == "flagged" and it["flags"] and it["review"] is None)
    or (mode == "unchecked" and it["review"] is None) or (mode == "checked" and it["review"] is not None))]

if not shown:
    st.html(ui.callout("good", "<b>Nothing left in this list.</b> Pick another list above to see more."))
else:
    ids = [it["row"]["announcement_id"] for it in shown]
    current_id = st.session_state.get("rev-id")
    if current_id not in ids:
        current_id = ids[0]
    idx = ids.index(current_id)
    it = shown[idx]
    row, s, review = it["row"], it["suggestion"], it["review"]
    later = [i for i in ids[idx + 1:] + ids[:idx]]
    next_id = later[0] if later else None

    with st.container(key="card-rev-filing"):
        when = ui.full_when(row["published_at"]) if row.get("published_at") else "time not given"
        st.html(ui.card_header(f"{idx + 1} of {len(shown)} in this list",
                               f"filing {row['position']} of {total} · NSE time · {ui.esc(when)}"))
        badge = (f'<span class="rev-badge rev-checked">Checked by you: {ui.esc(L.CHOICE_NAMES[review["importance"]])}'
                 '</span>' if review else '<span class="rev-badge rev-unchecked">AI suggestion · not checked</span>')
        reasons = "".join(ui.chip(V.REASONS[f]) for f in it["flags"])
        st.html(f'<div class="rev-company">{ui.esc(row["company"] or "Company not given")}</div>'
                f'<div class="rev-meta">{ui.chip(row["subject"] or "No subject")}{badge}{reasons}</div>'
                f'<div class="rev-text">{_text_with_quote(row["text"] or "No text given", (s or {}).get("evidence_quote") or "")}</div>')
        if s:
            gaps = "".join(f"<li>{ui.esc(g)}</li>" for g in s["missing_information"])
            quote = (f'<p>Quote it relied on: “{ui.esc(s["evidence_quote"])}”</p>' if s["evidence_quote"] else "")
            st.html('<div class="rev-ai"><div class="rev-ai-top">AI suggests '
                    f'<b>{ui.esc(L.CHOICE_NAMES[s["importance"]])}</b>'
                    f'<span>{ui.esc(s["event_category"])}</span><span>confidence {ui.esc(s["confidence"])}</span></div>'
                    f'<p>{ui.esc(s["explanation"])}</p>{quote}'
                    + (f'<p>Not stated in the text:</p><ul>{gaps}</ul>' if gaps else "")
                    + f'<div class="rev-model">{ui.esc(s["model"])} · {ui.esc(s["prompt_version"])} · unverified</div>'
                    '</div>')
        else:
            st.html(ui.callout("warn", "<b>No usable AI answer for this filing.</b> The model's replies were "
                                       "rejected or failed. You can still give your own answer."))
        if review:
            st.html(f'<div class="rev-was">Your check: <b>{ui.esc(L.CHOICE_NAMES[review["importance"]])}</b>'
                    f' ({"kept the AI" if review["decision"] == "kept" else "your own answer"}) · pick again to '
                    'change it</div>')
        cols = st.columns(4, gap="small")
        for col, level in zip(cols, L.CHOICES):
            label = L.CHOICE_NAMES[level] + (" · AI" if s and s["importance"] == level else "")
            col.button(label, key=f"rev-choice-{level}",
                       type="primary" if review and review["importance"] == level else "secondary",
                       on_click=_check, args=(row["announcement_id"], level, s, next_id, L.SAMPLES[version].guide),
                       width="stretch")
        back, _, ahead = st.columns([1, 2, 1], vertical_alignment="center")
        back.button("Previous", key="rev-prev", icon=":material/arrow_back:", disabled=idx == 0,
                    on_click=_go, args=(ids[max(idx - 1, 0)],), type="tertiary")
        ahead.button("Next", key="rev-next", icon=":material/arrow_forward:", disabled=idx >= len(ids) - 1,
                     on_click=_go, args=(ids[min(idx + 1, len(ids) - 1)],), type="tertiary")

with st.expander("How the flags work"):
    st.html('<div class="rev-tiers">' + "".join(f"<div><b>{ui.esc(name)}</b>{ui.esc(about)}</div>" for name, about in (
        (V.REASONS["no_answer"], "The model's replies were rejected (not JSON, wrong shape, or a quote that is not "
                                 "in the text) or the model failed."),
        (V.REASONS["significant"], "The AI says High, or the kind of event is results, an order, a merger or "
                                   "acquisition, fund raising, legal action, or a default or fraud."),
        (V.REASONS["uncertain"], "The AI says Can't tell, or says its own confidence is low."),
        (V.REASONS["disagree"], "One says High and the other says Low. The keyword rules only read NSE's subject."),
        (V.REASONS["short_quote"], "The AI's supporting quote is only a word or two, and is not NSE's whole subject "
                                   "line. Check that it really supports the answer."),
    )) + "</div>")

score = V.scorecard(rows, suggestions, reviews, blind)
ref = score["reference"]
with st.container(key="card-rev-score"):
    st.html(ui.card_header("How far to trust the AI", "three different numbers, kept apart"))
    if ref["ai"]["n"]:
        ref_body = (f'<span class="rev-big">{V.pct(ref["ai"]["rate"])}</span>AI matches your blind label on '
                    f'{ref["ai"]["hits"]} of {ref["ai"]["n"]} test filings (±{ref["ai"]["margin"] * 100:.0f} points). '
                    f'Keyword rules on the same filings: {V.pct(ref["rules"]["rate"])}.'
                    + ("" if ref["ai"]["enough"] else f" Fewer than {V.MIN_REFERENCE} filings: too few to judge."))
    else:
        ref_body = ('<span class="rev-big">Not measured yet</span>This needs labels made without seeing the AI '
                    '(Label filings page), on test filings.')
    st.html('<div class="rev-tiers">'
            f'<div><b>Agreement with keyword rules</b><span class="rev-big">{V.pct(score["agreement"]["rate"])}</span>'
            f'{score["agreement"]["hits"]} of {score["agreement"]["n"]}. Not accuracy: two methods agreeing does not '
            'show that either is right.</div>'
            f'<div><b>Your checks</b><span class="rev-big">{V.pct(score["kept"]["rate"])}</span>You kept the AI\'s '
            f'answer on {score["kept"]["hits"]} of {score["kept"]["n"]} checked. Not accuracy: you saw its answer '
            'first.</div>'
            f'<div><b>Reference accuracy</b>{ref_body} Your labels are a reference, not objective truth.</div>'
            '</div>')

_footer()
