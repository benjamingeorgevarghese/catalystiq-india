"""Label filings: build the answer key that the rules baseline (and later an AI model) is graded against.

One filing at a time: the person reads NSE's text and picks High, Medium, Low or Can't tell. Labels go to
data/labels.db (catalystiq.importance.labels); the main NSE database is only read, when the sample is drawn.
The rules' guess and each filing's half (practice/test, random/spread) are never shown, so they cannot
sway a label. The source link is left out on purpose: the AI will see only this text.

Blind re-check: a second pass over labelled test filings in a chosen range, with the earlier label hidden. Each
answer is a new label (labels are append-only and the newest counts); the first label stays in the file, so the two
passes can be compared. A filing counts as re-checked once it has two or more labels.
"""
from __future__ import annotations

import streamlit as st

from catalystiq.importance import glossary as G
from catalystiq.importance import labels as L
from catalystiq.importance import rules as R
from catalystiq.importance import sample as S
from catalystiq.importance import score as SC
from catalystiq.viewer import samples, ui
from catalystiq.viewer import queries as Q

STYLE = """<style>
.lab-company{font-size:21px;line-height:1.25;font-weight:750;letter-spacing:-.01em;color:var(--ciq-ink)}
.lab-meta{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:8px;font-size:12.5px;color:var(--ciq-ink-3)}
.lab-text{margin-top:14px;padding:16px 18px;border-radius:14px;background:var(--ciq-surface-2);
  border:1px solid var(--ciq-line);font-size:15px;line-height:1.65;color:var(--ciq-ink);white-space:pre-wrap;
  overflow-wrap:anywhere}
.lab-was{margin-top:12px;font-size:13px;color:var(--ciq-ink-2)}.lab-was b{color:var(--ciq-ink)}
[class*="st-key-lab-choice-"] button{width:100%;min-height:52px;border-radius:14px;font-weight:700;font-size:15px}
.st-key-lab-choice-high button{border:2px solid #DC3C3D}
.st-key-lab-choice-medium button{border:2px solid #C27C00}
.st-key-lab-choice-low button{border:2px solid #46536A}
.st-key-lab-choice-unclear button{border:2px dashed #8C9AB0}
[class*="st-key-lab-choice-"] button[kind="primary"]{color:#fff}
.st-key-lab-choice-high button[kind="primary"]{background:#DC3C3D}
.st-key-lab-choice-medium button[kind="primary"]{background:#C27C00}
.st-key-lab-choice-low button[kind="primary"]{background:#46536A}
.st-key-lab-choice-unclear button[kind="primary"]{background:#8C9AB0}
.lab-progress{display:flex;flex-wrap:wrap;align-items:center;gap:8px 18px;padding:14px 18px;border-radius:16px;
  background:var(--ciq-surface);border:1px solid var(--ciq-line);box-shadow:0 10px 28px rgba(15,27,45,.06);
  font-size:13.5px;color:var(--ciq-ink-2)}
.lab-progress b{color:var(--ciq-ink);font-weight:750}
.lab-done{margin-right:auto;font-size:15px}
.lab-count{display:inline-flex;align-items:center;gap:7px}
.lab-count i{width:9px;height:9px;border-radius:50%;display:inline-block}
.lab-guide{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}
.lab-guide div{padding:12px 14px;border-radius:12px;background:var(--ciq-surface-2);border:1px solid var(--ciq-line);
  font-size:13px;line-height:1.55;color:var(--ciq-ink-2)}
.lab-guide b{display:block;margin-bottom:4px;font-size:14px;color:var(--ciq-ink)}
</style>"""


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
        st.session_state.pop("lab-error", None)
        st.session_state.pop("lab-pos", None)
    except L.LabelsError as exc:
        st.session_state["lab-error"] = str(exc)


def _save(path, ann_id: int, choice: str) -> bool:
    try:
        conn = L.connect(path)
        try:
            L.record_label(conn, ann_id, choice)
        finally:
            conn.close()
        st.session_state.pop("lab-error", None)
        return True
    except L.LabelsError as exc:
        st.session_state["lab-error"] = str(exc)
        return False


def _label(path, ann_id: int, choice: str, next_pos: int) -> None:
    if _save(path, ann_id, choice):
        st.session_state["lab-pos"] = next_pos


def _recheck(path, ann_id: int, choice: str) -> None:
    _save(path, ann_id, choice)


def _go(pos: int) -> None:
    st.session_state["lab-pos"] = pos


def _footer() -> None:
    st.html('<div class="ciq-foot">Labels are saved in data/, one file per sample. NSE data is only read, never changed. '
            'Research use only, not investment advice.</div>')


st.html(STYLE)
ui.header("Label filings", "Build the answer key for the AI importance classifier: read each filing and say how "
          "much it matters. Your labels grade the rules baseline now, and an AI model later.", eyebrow="Evaluation")

version = samples.pick()
spec = L.SAMPLES[version]
frozen = version in L.FROZEN_SAMPLES
if st.session_state.get("lab-sample") != version:          # a different sample: start from its first filing
    st.session_state["lab-sample"] = version
    st.session_state.pop("lab-pos", None)

if st.session_state.get("lab-error"):
    st.html(ui.callout("critical", f"<b>Not done.</b> {ui.esc(st.session_state['lab-error'])}"))

path = L.labels_db_path(version)
conn = None
if path.exists():
    try:
        conn = L.connect(path)
    except L.LabelsError as exc:
        st.html(ui.callout("critical", f"<b>Cannot use the labels file.</b> {ui.esc(exc)}"))
        _footer()
        st.stop()
rows = L.sample_rows(conn) if conn else []

if not rows:
    with st.container(key="card-lab-start"):
        st.html(ui.card_header(f"Start: draw the filings for {ui.esc(version)}", "once, then fixed"))
        days = (f" published from {spec.first_day} to {spec.last_day} (IST)" if spec.first_day else "")
        st.html(f'<p class="ciq-p">This picks <b>{S.RANDOM_SIZE + S.SPREAD_SIZE}</b> company announcements{days} '
                f'from your database: {S.RANDOM_SIZE} at random (the real day-to-day mix) and {S.SPREAD_SIZE} spread '
                'across NSE\'s subjects, so rare kinds such as orders and acquisitions appear too. Fund NAV '
                'notices are left out. The set is fixed once drawn, so every score uses the same filings. '
                f'It is saved in data/{ui.esc(spec.file)}; NSE data is only read. Labels follow '
                f'{ui.esc(spec.guide)}.</p>')
        ready_day = S.ready_on(version)
        waiting = bool(ready_day) and S.today() < ready_day
        if waiting:
            st.html(ui.callout("info", f"<b>Not yet.</b> These filings can be drawn from "
                                       f"<b>{ready_day.isoformat()}</b>, once all their days are complete."))
        st.button("Draw the filings", key="lab-draw", type="primary", icon=":material/playlist_add:",
                  on_click=_draw, args=(version,), disabled=waiting)
    if conn:
        conn.close()
    _footer()
    st.stop()

labels = L.current_labels(conn)
progress = L.progress(conn)
times_labelled = dict(conn.execute("SELECT announcement_id, count(*) FROM labels GROUP BY announcement_id"))
conn.close()

total = len(rows)
by_pos = {r["position"]: r for r in rows}
unlabelled = [r["position"] for r in rows if r["announcement_id"] not in labels]
pos = st.session_state.get("lab-pos")
if pos not in by_pos:
    pos = unlabelled[0] if unlabelled and not frozen else 1
row = by_pos[pos]
ann_id = row["announcement_id"]

DOTS = {"high": "#DC3C3D", "medium": "#C27C00", "low": "#46536A", "unclear": "#8C9AB0"}
counts = "" if st.session_state.get("lab-recheck") else "".join(      # hidden while re-checking: a count
    f'<span class="lab-count"><i style="background:{DOTS[c]}"></i>{ui.esc(L.CHOICE_NAMES[c])} '  # that moves
    f'<b>{progress["counts"][c]}</b></span>' for c in L.CHOICES)                            # gives away the old label
st.html('<div class="lab-progress">'
        f'<span class="lab-done"><b>{progress["labelled"]}</b> of {total} labelled</span>' + counts + "</div>")
st.progress(progress["labelled"] / total if total else 0.0)

if frozen:
    st.html(ui.callout("info", f"<b>{ui.esc(version)} is frozen.</b> Its labels are the final reference for "
                               "candidate-v1, so they can be read here but not changed. New labels go to the "
                               "current sample."))
recheck = False if frozen else st.toggle("Blind re-check: hide my earlier labels", key="lab-recheck",
                    help="A second look at test filings you have already labelled. Your first label stays saved but "
                         "is not shown; your new answer becomes the label that counts.")
if recheck:
    lo, hi = st.columns(2)
    first = lo.number_input("From filing", min_value=1, max_value=total, value=1, step=1, key="lab-rc-from")
    last = hi.number_input("To filing", min_value=1, max_value=total, value=total, step=1, key="lab-rc-to")
    in_range = [r for r in rows if r["split"] == "test" and first <= r["position"] <= last
                and r["announcement_id"] in labels]
    todo = [r for r in in_range if times_labelled.get(r["announcement_id"], 0) < 2]
    done = len(in_range) - len(todo)
    st.html(f'<div class="lab-progress"><span class="lab-done"><b>{done}</b> of {len(in_range)} re-checked '
            f'(filings {first} to {last})</span></div>')
    st.progress(done / len(in_range) if in_range else 0.0)
    if not todo:
        st.html(ui.callout("good", "<b>Nothing left to re-check in this range.</b> Turn the re-check off to go back "
                                   "to normal labelling."))
    else:
        row = todo[0]
        with st.container(key="card-lab-filing"):
            when = ui.full_when(row["published_at"]) if row.get("published_at") else "time not given"
            st.html(ui.card_header(f"Re-check: filing {row['position']} of {total}", f"NSE time · {ui.esc(when)}"))
            st.html(f'<div class="lab-company">{ui.esc(row["company"] or "Company not given")}</div>'
                    f'<div class="lab-meta">{ui.chip(row["subject"] or "No subject")}</div>'
                    f'<div class="lab-text">{ui.esc(row["text"] or "No text given")}</div>')
            cols = st.columns(4, gap="small")
            for col, choice in zip(cols, L.CHOICES):
                col.button(L.CHOICE_NAMES[choice], key=f"lab-choice-{choice}", type="secondary",
                           on_click=_recheck, args=(path, row["announcement_id"], choice), width="stretch")

after = [p for p in unlabelled if p > pos] + [p for p in unlabelled if p < pos]
next_pos = next((p for p in after if p != pos), min(pos + 1, total))

if not recheck:
    with st.container(key="card-lab-filing"):
        when = ui.full_when(row["published_at"]) if row.get("published_at") else "time not given"
        st.html(ui.card_header(f"Filing {pos} of {total}", f"NSE time · {ui.esc(when)}"))
        current = labels.get(ann_id)
        st.html(f'<div class="lab-company">{ui.esc(row["company"] or "Company not given")}</div>'
                f'<div class="lab-meta">{ui.chip(row["subject"] or "No subject")}</div>'
                f'<div class="lab-text">{ui.esc(row["text"] or "No text given")}</div>'
                + (f'<div class="lab-was">Your label: <b>{ui.esc(L.CHOICE_NAMES[current])}</b>'
                   + ("" if frozen else " · pick again to change it") + '</div>' if current else ""))
        if not frozen:
            cols = st.columns(4, gap="small")
            for col, choice in zip(cols, L.CHOICES):
                col.button(L.CHOICE_NAMES[choice], key=f"lab-choice-{choice}",
                           type="primary" if current == choice else "secondary",
                           on_click=_label, args=(path, ann_id, choice, next_pos), width="stretch")
        back, _, ahead = st.columns([1, 2, 1], vertical_alignment="center")
        back.button("Previous", key="lab-prev", icon=":material/arrow_back:", disabled=pos <= 1,
                    on_click=_go, args=(pos - 1,), type="tertiary")
        ahead.button("Next", key="lab-next", icon=":material/arrow_forward:", disabled=pos >= total,
                     on_click=_go, args=(pos + 1,), type="tertiary")


with st.expander(f"How to label ({spec.guide})", expanded=progress["labelled"] == 0):
    guide = L.GUIDES[spec.guide]
    st.html('<div class="lab-guide">' + "".join(
        f'<div><b>{ui.esc(L.CHOICE_NAMES[c])}</b>{ui.esc(guide[c])}</div>' for c in L.CHOICES) + "</div>")
    if L.GUIDE_RULES[spec.guide]:
        st.html('<p class="ciq-p"><b>Rules, in order:</b></p><ol class="ciq-p">'
                + "".join(f"<li>{ui.esc(r)}</li>" for r in L.GUIDE_RULES[spec.guide]) + "</ol>")
    st.html('<p class="ciq-p">Judge only from the text shown. The link to NSE\'s document is left out on purpose: '
            'the AI will be given exactly this text, so the answer key must be fair to it. You can go back and '
            'change any label; the newest one counts.</p>')

with st.expander("What the terms mean"):
    st.html('<p class="ciq-p">Plain meanings of words that appear in NSE filings. They say what an event is, not '
            'how much it matters: that is your call, with the guide above.</p>')
    find = st.text_input("Find a term", key="lab-glossary-find", placeholder="for example: buyback, record date",
                         label_visibility="collapsed").strip().lower()
    terms = [(t, m) for t, m in G.GLOSSARY if not find or find in t.lower() or find in m.lower()]
    st.html('<div class="lab-guide">' + "".join(f'<div><b>{ui.esc(t)}</b>{ui.esc(m)}</div>' for t, m in terms)
            + "</div>" if terms else '<p class="ciq-p">No term matches.</p>')

if not unlabelled:
    st.html(ui.callout("good", f"<b>All {total} filings are labelled.</b> Below is how the rules baseline "
                               "scores against your answer key. You can still review or change any label."))
    test_rows = [r for r in rows if r["split"] == "test"]
    gold = {r["announcement_id"]: labels[r["announcement_id"]] for r in test_rows}
    result = SC.score(gold, R.predict_all(test_rows))
    with st.container(key="card-lab-score"):
        st.html(ui.card_header("Rules baseline scorecard",
                               f"{ui.esc(R.RULES_VERSION)} · test filings · <b>{result['scored']}</b> scored, "
                               f"{result['unclear']} Can't tell left out"))
        st.html(ui.kpis([("Agreement", SC.pct(result["agreement"]),
                          f"{result['correct']} of {result['scored']} match your label")]))
        st.html(ui.html_table(
            ["Your label", "Filings", "Caught by rules", "Right when rules say so"],
            [[ui.esc(L.CHOICE_NAMES[lv]), str(v["labelled"]), SC.pct(v["recall"]), SC.pct(v["precision"])]
             for lv, v in result["levels"].items()]))

_footer()
