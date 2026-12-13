"""Mission Control -- the parent's home base. Five views, chosen by a button
row: Review (his turned-in work), Board (every subject's stories on one week),
Plan a lesson (pick a subject and topic, generate the whole thing as a
multi-day series), Course records (progress, the report card, and the hours
ledger), and Setup (set-once settings plus the parent-admin pages).

The old day-by-day "Plan next week" batch planner was removed in full
(reported: "remove that 100%"). Planning is now the per-subject Plan-a-lesson
view -- the same panel each subject page used to carry, consolidated here so
there's one place to plan. Each subject's panel lives in
`compass.ui.render_subject_plan_panel`.

Parent-only throughout: planning means previewing lesson content before he's
meant to see it, same reasoning as everywhere else generation happens.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import partial

import streamlit as st

from compass import config, gradebook, spelling, weekly
from compass.agents.framework import GeneratedLesson, TopicProposal
from compass.compliance import build_report
from compass.export import (
    lesson_to_docx,
    lesson_to_pdf,
    suggested_filename,
    suggested_pdf_filename,
)
from compass.subjects import SUBJECT_KEYS, label
from compass.ui import (
    api_status_banner,
    hand_in_summary,
    log_lesson_form,
    md,
    page_setup,
    parent_only,
    render_board_backlog,
    render_board_days,
    render_board_move_notice,
    render_reading_board_card,
    render_message_thread,
    render_earned_rewards,
    render_weekly_reward_approval,
    render_quick_log,
    quick_approve_khan,
    render_lesson_review,
    render_life_skill_review_card,
    render_day_target_editor,
    render_spelling_settings,
    render_spelling_review,
    render_art_card_generator,
    render_art_gallery,
    render_enrichment_generator,
    render_khan_course_importer,
    render_khan_course_tracker,
    render_khan_clear_control,
    render_khan_spinoff_tool,
    render_khan_mastery_confirmations,
    render_khan_grade_logger,
    render_quick_card_form,
    render_khan_score_recorder,
    render_lightning_lesson_panel,
    render_report_card,
    render_rewind_generator,
    render_story_move_control,
    render_subject_plan_panel,
    render_travel_delete,
    render_week_planner,
    render_xp_reward_editor,
    series_day_title,
)

# Friendly names for an activity's `source` -- its "type" in the record filter and
# the badge on each row. Unknown sources fall back to a title-cased version, so the
# filter stays correct even for a source added later that isn't listed here.
_RECORD_SOURCE_LABELS = {
    "khan": "📗 Khan lesson",
    "quiz": "📝 Quiz / test",
    "manual": "✍️ Logged by hand",
    "quick_log": "⚡ Quick-log",
    "reading": "📖 Reading",
    "free_reading": "📖 Free reading",
    "life_skills": "🛠️ Life skill",
    "coding": "💻 Coding",
    "big_projects": "🏗️ Big project",
    "travel_journal": "🧭 Travel journal",
    "morning_routine": "☀️ Morning routine",
    "resource": "🔗 Lesson resource",
}


def _record_source_label(source: str) -> str:
    return _RECORD_SOURCE_LABELS.get(source, (source or "other").replace("_", " ").title())


db, student = page_setup("Mission Control", icon="🚀")

st.title("🚀 Mission Control")
st.caption(
    "The parent's home base: review what he's turned in, see the week laid out on the "
    "board, plan a lesson (pick a topic and it generates the whole thing as a day-by-day "
    "series), keep the course records (grades, hours & progress), and set things up."
)

if not parent_only("Weekly planning is for your parent."):
    st.stop()

# The old top "parent-admin hub" row is gone -- it mixed daily surfaces with
# set-once admin and made the page feel cluttered ("mission control is not well
# put together"). Course records is now one of the workflow view buttons below,
# and the set-once admin pages (Profile, Compliance, Spend) are gathered under
# the Setup view. The parent-admin pages stay folded out of the sidebar; they're
# reached from inside Mission Control instead.

# --- the review queue: reading his work and acting on it ------------------------


def _lesson_date(lesson: dict) -> str:
    """The date that actually matters for review: the day a lesson is
    *planned for*, if it was batch-planned -- not when it happened to be
    generated. Those agree for an ordinary on-demand lesson, but not once a
    whole week gets batch-planned in one sitting: every lesson in that batch
    shares the same created_at, which tells you nothing about which day each
    one is actually for."""
    return (lesson.get("metadata") or {}).get("planned_for") or lesson["created_at"][:10]


def _review_summary(lesson: dict) -> str:
    """A one-line, at-a-glance read of what's waiting inside a review card --
    what shows on the collapsed bar so you can triage the whole list without
    opening every one. Hand-ins waiting, whether the quiz is done and how he
    scored: the two things that decide whether this one needs a careful read
    or a quick approve."""
    payload = lesson.get("payload") or {}
    metadata = lesson.get("metadata") or {}
    bits: list[str] = []

    activities = payload.get("activities") or []
    hand_ins = sum(
        1
        for a in activities
        if a.get("kind") == "writing" or a.get("requires_written_response")
    )
    if hand_ins:
        bits.append(f"✍️ {hand_ins} hand-in{'s' if hand_ins != 1 else ''}")

    if payload.get("quiz"):
        quiz_result = metadata.get("quiz_result") or {}
        if quiz_result.get("total"):
            correct, total = quiz_result["correct"], quiz_result["total"]
            trophy = " 🎯" if quiz_result.get("passed") else ""
            bits.append(f"📝 quiz {correct}/{total}{trophy}")
        else:
            bits.append("📝 quiz not taken")

    minutes = sum(a.get("minutes", 0) for a in activities)
    if minutes:
        bits.append(f"⏱️ {minutes}m")

    return " · ".join(bits)


def _needs_attention(lesson: dict, today_iso: str) -> bool:
    """Genuinely waiting on you: he's turned it in, or it's overdue and still
    untouched -- but only within its own week. Once that week ends it's
    backlogged instead: out of his own view entirely, and no longer
    something today's date should keep flagging as urgent. A lesson sent
    back for revision is waiting on HIM, not you."""
    if lesson["status"] == "submitted":
        return True
    if lesson["status"] == "needs_revision":
        return False
    planned_for = (lesson.get("metadata") or {}).get("planned_for")
    if not planned_for or planned_for >= today_iso:
        return False
    return not weekly.is_backlogged(lesson, today_iso)


def _review_badge(lesson: dict, today_iso: str) -> str:
    if lesson["status"] != "planned":
        return {
            "completed": "✅ completed",
            "skipped": "⏭️ skipped",
            "submitted": "📤 turned in — waiting on you",
            "needs_revision": "↩️ sent back — waiting on him",
        }[lesson["status"]]
    if (lesson.get("metadata") or {}).get("held_back"):
        return "🗄️ backlogged"
    planned_for = (lesson.get("metadata") or {}).get("planned_for")
    if planned_for and planned_for < today_iso:
        return "⚠️ overdue"
    return "🕓 planned"


# A small colored subject pill for the review rows -- so you can scan the queue
# by subject (Math, Science, Life Skills…) at a glance. Emoji + a tinted chip.
_SUBJECT_EMOJI = {
    "math": "🔢", "science": "🔬", "reading": "📖", "writing": "✍️",
    "language": "🔤", "spelling": "🔡", "history": "🏛️", "social_studies": "🌍",
    "health": "❤️", "occupational_education": "🛠️", "art_and_music": "🎨",
}
_SUBJECT_CHIP_COLORS = {
    "math": ("#e5ecfb", "#2d4f9e"), "science": ("#def0e7", "#1f7a50"),
    "reading": ("#efe6fa", "#6b3fab"), "writing": ("#efe6fa", "#6b3fab"),
    "language": ("#efe6fa", "#6b3fab"), "spelling": ("#efe6fa", "#6b3fab"),
    "history": ("#f7ead0", "#9a6a12"), "social_studies": ("#f7ead0", "#9a6a12"),
    "health": ("#fde4e4", "#b23a3a"), "occupational_education": ("#fbe6d6", "#b2561f"),
    "art_and_music": ("#fce6f1", "#a83a74"),
}


def _subject_chip(subject: str) -> str:
    """An inline HTML pill for a subject -- emoji + label on a tinted background."""
    emoji = _SUBJECT_EMOJI.get(subject, "📘")
    bg, fg = _SUBJECT_CHIP_COLORS.get(subject, ("#ebe4d0", "#5c543f"))
    return (
        f'<span style="display:inline-block; background:{bg}; color:{fg}; '
        f'font-weight:800; font-size:12px; padding:2px 10px; border-radius:999px; '
        f'white-space:nowrap;">{emoji} {label(subject)}</span>'
    )


def _render_review_card_body(lesson: dict, today_iso: str) -> None:
    """Everything inside a lesson's review card: the printable copies, the
    whole lesson laid out with his work and the grading controls inline
    (render_lesson_review), the manual hours form for the non-graded
    subjects, and the skip/remove/move actions."""
    st.caption(
        f"{lesson['agent']} agent · strategy: {lesson['strategy']} · "
        f"topic: {md(lesson['topic'])}"
    )
    if lesson["rationale"]:
        st.caption(f"Why: {md(lesson['rationale'])}")
    student_done_on = (lesson.get("metadata") or {}).get("student_done_on")
    if student_done_on and lesson["status"] == "submitted":
        st.caption(f"🎓 He turned this in on {student_done_on}.")
    # Tell you up front how many written pieces this lesson should produce, so
    # you know what to expect back to grade -- "1 hand in or 2 hand in
    # activities." Skipped silently when there's nothing to hand in.
    handins = hand_in_summary(lesson["payload"])
    if handins:
        st.markdown(f"**{handins}**")
    credits = lesson["payload"].get("subject_credits") or []
    if credits:
        st.markdown(
            "Credit: "
            + " · ".join(f"{label(c['subject'])} {c['minutes']}m" for c in credits)
        )
    download_columns = st.columns(3)
    # His clean worksheet to print for a paper day: no answer keys, writing lines
    # under the written activities, the quiz laid out to circle.
    download_columns[0].download_button(
        "🖨️ Worksheet",
        data=partial(lesson_to_pdf, lesson["payload"], parent=False),
        file_name=suggested_pdf_filename(lesson["payload"]),
        mime="application/pdf",
        key=f"pdf_worksheet_{lesson['id']}",
        help="Student copy — no answers, with space to write.",
    )
    # The same lesson with the answer keys, for grading it on paper.
    download_columns[1].download_button(
        "🖨️ Answer copy",
        data=partial(lesson_to_pdf, lesson["payload"], parent=True),
        file_name=suggested_pdf_filename(lesson["payload"]),
        mime="application/pdf",
        key=f"pdf_{lesson['id']}",
        help="Parent copy — includes every activity's answer key.",
    )
    download_columns[2].download_button(
        "📄 Word doc",
        data=partial(lesson_to_docx, lesson["payload"]),
        file_name=suggested_filename(lesson["payload"]),
        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        key=f"docx_{lesson['id']}",
    )
    # The whole lesson, laid out the way his own screen lays it out, with
    # each submission and its approve/send-back controls sitting right under
    # the activity that produced it -- so grading is one read top to bottom.
    render_lesson_review(db, student, lesson, key_prefix=f"review_{lesson['id']}")
    # For a graded subject, hours only ever get logged through the combined
    # Approve action inside render_lesson_review above. This plain form stays
    # for Life Skills and anything else that never goes through the gate.
    if lesson["status"] == "planned" and lesson["agent"] not in gradebook.GRADED_AGENTS:
        st.divider()
        generated = GeneratedLesson(
            lesson_id=lesson["id"],
            proposal=TopicProposal(
                topic=lesson["topic"],
                rationale=lesson["rationale"],
                strategy=lesson["strategy"],
            ),
            payload=lesson["payload"],
            warnings=[],
        )
        tier = (
            config.TIER_LIFE_SKILLS
            if lesson["agent"] == "life_skills"
            else config.TIER_CORE
        )
        log_lesson_form(
            db,
            student,
            generated,
            source=lesson["agent"],
            primary_subject=lesson["subject"],
            key_prefix=f"review_{lesson['id']}",
            tier=tier,
        )
    if lesson["status"] in ("planned", "submitted", "needs_revision"):
        st.divider()
        # A card he turned in by mistake -- or submitted without actually doing
        # the work -- should go BACK to him, not be destroyed. Reported: a Khan
        # card was submitted without being worked on; the parent hit "Remove" to
        # clear it from the queue and it was hard-deleted with no way to get it
        # back. So a submitted card gets a plain, non-destructive "send it back,"
        # and the irreversible delete now sits behind a confirm (tucked away, and
        # labelled for accidental duplicates only) so it can't be a one-tap slip.
        if lesson["status"] == "submitted":
            if st.button(
                "↩️ Send back to him (he'll redo it)",
                key=f"sendback_{lesson['id']}", width="stretch",
            ):
                db.set_lesson_status(lesson["id"], "needs_revision")
                st.rerun()
        if st.button("⏭️ Mark skipped instead", key=f"skip_{lesson['id']}"):
            db.set_lesson_status(lesson["id"], "skipped")
            st.rerun()
        with st.expander("🗑️ Delete this card for good"):
            st.caption(
                "Permanently deletes the card — nothing to undo. Use this only for "
                "an accidental duplicate. To get a mistakenly-submitted card back "
                "to him, use **Send back to him** above instead."
            )
            confirm = st.checkbox(
                "Yes, delete it for good", key=f"remove_confirm_{lesson['id']}"
            )
            if st.button(
                "🗑️ Delete", key=f"remove_lesson_{lesson['id']}",
                disabled=not confirm, type="primary",
            ):
                db.delete_lesson(lesson["id"])
                st.rerun()
        # A lesson sent back for a redo is still an open story that might
        # genuinely need a later day. Not offered for 'submitted': it's
        # already turned in and waiting on a decision, not something to
        # reschedule out from under that.
        if lesson["status"] in ("planned", "needs_revision"):
            # No collision check on the target day: two lessons of the same
            # subject can share a day on purpose, so moving one is never
            # blocked ("just dont block me moving subject into a day").
            render_story_move_control(
                key=f"lesson_{lesson['id']}",
                active=not weekly.is_backlogged(lesson, today_iso),
                scheduled_for=(lesson.get("metadata") or {}).get("planned_for"),
                set_active=lambda a, lid=lesson["id"]: (
                    db.unhold_lesson(lid) if a else db.send_to_backlog(lid)
                ),
                schedule=lambda d, lid=lesson["id"]: db.reschedule_lesson(lid, d) if d else None,
            )

    # A card approved by mistake that still needs doing: reopen it. This clears
    # the hours the approval logged and puts the card back on today's board as a
    # fresh 'to-do'. Reported: "these records I accidentally approved and they
    # still need to be done ... how do I get the khan card back ... onto his board?"
    if lesson["status"] == "completed":
        st.divider()
        st.caption(
            "Approved by mistake and it still needs to be done? **Reopen** it — "
            "that removes the hours this approval logged and puts the card back on "
            "**today's board** for him to do."
        )
        if st.button(
            "↩️ Reopen & put back on the board",
            key=f"reopen_lesson_{lesson['id']}", type="primary", width="stretch",
        ):
            removed = db.reopen_lesson(lesson["id"])
            landing = weekly.next_school_day()
            db.reschedule_lesson(lesson["id"], landing.isoformat())
            hrs = " (cleared the logged hours)" if removed else ""
            st.toast(
                f"↩️ Reopened onto the board for {landing.strftime('%a %b %-d')}{hrs}. "
                "Use 📅 on the card to move it to any day."
            )
            st.rerun()


def _render_review_card(lesson: dict, today_iso: str, *, open: bool = False) -> None:
    """One lesson's review row: a subject chip + one-line summary, with the
    actions right on the bar so routine work is cleared without opening anything.

    The old design made every approve a dive into a deep expander, and the rerun
    afterward dumped you at the bottom of the page (reported). Now a **Khan card**
    -- Khan carried the teaching and auto-scored the quiz, so there's nothing to
    hand-grade -- gets a one-tap **✅ Approve** right on the row; a graded Tier-1
    lesson (math/science/english/history) still says "open to grade" because its
    activities genuinely need reading. **Send back** is one tap for anything he's
    turned in. **Open** reveals the full grader inline, its state kept in
    session_state so grading actions inside never re-collapse it.

    `open` only sets the starting state (expanded for the one-item case, collapsed
    for the quieter overdue/sent-back/history lists)."""
    subject_tag = f"{_SUBJECT_EMOJI.get(lesson['subject'], '📘')} {label(lesson['subject'])}"
    # The quieter lists (overdue, planned-ahead, sent-back, history) aren't the
    # grade-it-now queue, so they stay plain expanders -- now carrying the subject
    # in the label so you can still scan them by subject.
    if lesson["status"] != "submitted":
        header = (
            f"{subject_tag} · {_review_badge(lesson, today_iso)} · "
            f"{_lesson_date(lesson)} · {series_day_title(lesson)}"
        )
        summary = _review_summary(lesson)
        if summary:
            header += f"  ·  {summary}"
        with st.expander(header, expanded=open):
            _render_review_card_body(lesson, today_iso)
        return

    open_key = f"reviewopen_{lesson['id']}"
    if open_key not in st.session_state:
        st.session_state[open_key] = open
    body_open = st.session_state[open_key]

    submitted = lesson["status"] == "submitted"
    one_tap = submitted and lesson["agent"] == "khan"

    meta_bits = [_review_badge(lesson, today_iso), _lesson_date(lesson)]
    summary = _review_summary(lesson)
    if summary:
        meta_bits.append(summary)

    with st.container(border=True, key=f"reviewrow_{lesson['id']}"):
        cols = st.columns([7, 2, 2, 2], vertical_alignment="center")
        cols[0].markdown(
            f"{_subject_chip(lesson['subject'])} &nbsp; **{md(series_day_title(lesson))}**",
            unsafe_allow_html=True,
        )
        cols[0].caption(" · ".join(meta_bits))
        if cols[1].button(
            "Close ▴" if body_open else "Open ▾",
            key=f"reviewtoggle_{lesson['id']}", width="stretch",
        ):
            st.session_state[open_key] = not body_open
            st.rerun()
        if one_tap:
            if cols[2].button(
                "✅ Approve", key=f"quickappr_{lesson['id']}",
                type="primary", width="stretch",
            ):
                quick_approve_khan(db, student, lesson)
                st.toast("Approved ✅")
                st.rerun()
        elif submitted:
            cols[2].caption("open to grade →")
        if submitted:
            if cols[3].button(
                "↩︎ Send back", key=f"quicksb_{lesson['id']}", width="stretch",
            ):
                db.send_lesson_back(lesson["id"], "")
                st.toast("Sent back to him ↩︎")
                st.rerun()
        if body_open:
            _render_review_card_body(lesson, today_iso)


_TRAVEL_REVIEW_BADGES = {
    "submitted": "📤 turned in — waiting on you",
    "needs_revision": "↩️ sent back — waiting on him",
}


def _render_travel_review_card(entry: dict, *, open: bool = False) -> None:
    """A submitted (or sent-back) travel entry, reviewable right here -- same
    Approve/Send back actions as pages/9_Landons_Travels.py, so a trip
    waiting on you doesn't only show up if you happen to visit that page.
    Approving logs the same flat Writing/Social Studies credit it always
    has."""
    badge = _TRAVEL_REVIEW_BADGES[entry["status"]]
    title = entry["title"] or entry["state"] or "Untitled trip"
    header = f"{badge} · {entry['visited_on']} · 🧭 {md(title)}"

    def _body() -> None:
        if entry["story"]:
            st.write(md(entry["story"]))
        if entry["status"] == "needs_revision" and entry["revision_note"].strip():
            st.caption(f"You sent this back: {md(entry['revision_note'].strip())}")
        if entry["status"] == "submitted":
            feedback_note = st.text_area(
                "Feedback (optional, shown to him)",
                key=f"mc_approve_feedback_{entry['id']}",
                height=140,
                placeholder="e.g. Great detail about the hike -- loved reading this one.",
            )
            review_columns = st.columns([1, 1, 4])
            if review_columns[0].button(
                "✅ Approve", key=f"mc_approve_travel_{entry['id']}", type="primary"
            ):
                db.approve_travel_entry(entry["id"], feedback_note.strip())
                st.rerun()
            reviewing = st.session_state.get("mc_reviewing_travel") == entry["id"]
            if review_columns[1].button(
                "Cancel" if reviewing else "↩️ Send back",
                key=f"mc_bounce_travel_{entry['id']}",
            ):
                st.session_state["mc_reviewing_travel"] = None if reviewing else entry["id"]
                st.rerun()
            if reviewing:
                with st.form(f"mc_send_back_travel_{entry['id']}"):
                    note = st.text_input(
                        "What should he fix or add?",
                        placeholder="e.g. more detail on what you actually did there",
                    )
                    if st.form_submit_button("Send back", type="primary"):
                        db.send_travel_entry_back(entry["id"], note.strip())
                        st.session_state["mc_reviewing_travel"] = None
                        st.rerun()
        # Delete it right here -- a bogus submission (a state you never visited)
        # can be removed without a trip to the Travels page. Confirm-gated.
        render_travel_delete(db, entry, key_prefix="mc")
        st.page_link("pages/9_Landons_Travels.py", label="Open in Landon's Travels", icon="🧭")

    with st.expander(header, expanded=open):
        _body()


# --- the parked-work and hours data every tab below reads ----------------------

today = date.today()
today_iso = today.isoformat()

# The review queue is fetched BY STATUS, with no recency cap: a lesson he's
# turned in is "waiting on you" whenever it was created, and a creation-capped
# fetch (list_lessons) could hide it behind a big batch of freshly-created cards
# -- a loaded Khan unit, a week planned as a series -- so a submitted lesson
# would silently never appear here even though his side counts it done.
to_review = db.lessons_by_status(
    student["id"], ("planned", "submitted", "needs_revision")
)
# History stays a bounded "recent" view -- it's an optional, tucked-away list of
# already-finished work, so the newest handful is all it needs to show.
history = [
    l for l in db.list_lessons(student["id"], limit=50)
    if l["status"] in ("completed", "skipped")
]

all_travel_entries = db.list_travel_entries(student["id"])
travel_to_review = [
    t for t in all_travel_entries if t["status"] in ("submitted", "needs_revision")
]

lesson_backlog = [
    l for l in to_review
    if l["status"] == "planned" and weekly.is_backlogged(l, today_iso)
]
lesson_backlog.sort(key=lambda l: (l.get("metadata") or {}).get("planned_for") or "")

all_projects = db.list_big_projects(student["id"])
project_backlog = []
for project in all_projects:
    if project["shelved"] or project["kind"] == "travel_log":
        continue
    remaining = [s for s in db.list_project_steps(project["id"]) if not s["completed_on"]]
    if remaining:
        project_backlog.append((project, remaining))

all_topics = db.list_choice_topics(student["id"])
topic_backlog = [
    t for t in all_topics if not t["active"] and t["status"] not in ("done", "declined")
]

backlog_count = (
    len(lesson_backlog)
    + sum(len(steps) for _, steps in project_backlog)
    + len(topic_backlog)
)

# What's actually waiting on you: turned-in and sent-back work, plus anything
# genuinely overdue. A lesson simply scheduled for a future day isn't a review.
# Project steps a student has submitted count here too, so the badge reflects
# everything the review tab actually surfaces below.
submitted_step_count = len(db.submitted_project_steps(student["id"]))
submitted_skill_count = len(db.submitted_life_skills(student["id"]))
needs_review_count = (
    sum(1 for l in to_review if _needs_attention(l, today_iso) or l["status"] == "needs_revision")
    + len(travel_to_review)
    + submitted_step_count
    + submitted_skill_count
)


# The day grid's colored pills and its own horizontal-scroll fix now live in
# ui.render_board_days (shared with the student's Home board). The backlog
# panel below keeps its own row-scroll CSS, since it's parent-only and not
# part of that shared grid.

# `st.columns` splits its parent width into equal fractions with no floor --
# on a real laptop-width browser (not just the wide monitor a screenshot
# gets taken on), 5 even columns squeezes each card's expander label
# narrower than a single long word, forcing it to wrap letter-by-letter
# instead of at word breaks. Real Kanban boards (Trello, Jira) solve this
# by giving each column a fixed minimum width and letting the *row* scroll
# horizontally rather than letting columns keep shrinking -- this CSS does
# the same, scoped to any st.container(key=...) whose key starts with
# "board_days_row" (the day board) or "backlog_row_" (one per Backlog
# panel epic's own row of cards), both wrapped around a `st.columns` call
# below.
_BOARD_SCROLL_CSS = """
<style>
div[class*="st-key-board_days_row"] div[data-testid="stHorizontalBlock"],
div[class*="st-key-backlog_row_"] div[data-testid="stHorizontalBlock"] {
  overflow-x: auto !important;
  flex-wrap: nowrap !important;
  padding-bottom: 6px;
}
div[class*="st-key-board_days_row"] div[data-testid="stColumn"],
div[class*="st-key-backlog_row_"] div[data-testid="stColumn"] {
  min-width: 220px !important;
  flex: 0 0 220px !important;
}
</style>
"""

# The workflow views are a button row, matching the parent-admin hub buttons
# above rather than a separate tab strip -- reported: "the review, board, plan
# the week ... and record. all buttons just like the others." The Backlog is
# folded into the Board (its own parked-work section below the sprint board),
# and Grades joins the row so "base for all parent stuff" actually holds every
# parent surface. `mc_view` is the active one; each section below renders only
# when it's selected (the `if mc_view == ...` blocks that used to be `with
# <tab>:`), so the button row behaves exactly like the tabs did.
_MC_VIEWS = [
    ("review", f"✅ Review ({needs_review_count})"),
    ("board", f"📋 Board · Backlog ({backlog_count})"),
    ("plan", "✍️ Plan"),
    ("records", "📕 Course records"),
    ("setup", "⚙️ Setup"),
]
if "mc_view" not in st.session_state:
    st.session_state["mc_view"] = "review"
mc_view = st.session_state["mc_view"]
_view_cols = st.columns(len(_MC_VIEWS))
for _i, (_view_key, _view_label) in enumerate(_MC_VIEWS):
    if _view_cols[_i].button(
        _view_label,
        key=f"mc_viewbtn_{_view_key}",
        width="stretch",
        type="primary" if _view_key == mc_view else "secondary",
    ):
        st.session_state["mc_view"] = _view_key
        st.rerun()
st.divider()

# --- Board: every subject's stories, one week, one place ------------------------
#
# The actual point of the whole redesign this tab is part of: before this,
# rearranging a story meant navigating into whichever subject's own page it
# lived on, then several clicks deep into a nested expander, to reach the
# exact same shared move control this tab now surfaces directly on every
# card. This tab changes nothing about *how* a story moves -- only where a
# parent has to go to do it.

if mc_view == "board":
    # Seeded once, before the buttons below ever run -- a button writes
    # straight into this same session_state key and reruns, so the
    # date_input picks up the jump on the very next run instead of needing
    # a second click. Defaults to this week on a fresh session.
    if "board_week_picker" not in st.session_state:
        st.session_state["board_week_picker"] = date.today()

    # One compact nav row: page a week at a time with ◀/▶, or jump to any week
    # with the calendar picker beside them (label hidden so it lines up with the
    # buttons). Everything writes the same board_week_picker key.
    jump_columns = st.columns([2, 2, 5])
    if jump_columns[0].button("◀ Prev week", key="board_jump_prev", width="stretch"):
        current = st.session_state.get("board_week_picker", date.today())
        st.session_state["board_week_picker"] = weekly.week_start(current) - timedelta(days=7)
        st.rerun()
    if jump_columns[1].button("Next week ▶", key="board_jump_next", width="stretch"):
        current = st.session_state.get("board_week_picker", date.today())
        st.session_state["board_week_picker"] = weekly.week_start(current) + timedelta(days=7)
        st.rerun()

    board_week_start = weekly.week_start(
        jump_columns[2].date_input(
            "Jump to any week",
            key="board_week_picker",
            label_visibility="collapsed",
            help="Pick any day and the board snaps to that week's Monday. "
            "The ◀/▶ buttons step one week at a time.",
        )
    )
    board_days = weekly.week_dates(board_week_start, include_friday=True)
    st.caption(
        f"{board_days[0].strftime('%b %-d')} – {board_days[-1].strftime('%b %-d, %Y')}"
    )
    render_board_move_notice()

    # The standing daily-reading card -- add or remove the everyday reading
    # assignment here; removing it also clears his Due-today reading tile.
    render_reading_board_card(db, student, can_edit=True)

    board = weekly.board_for_week(db, student, board_week_start)
    today_iso_for_board = date.today().isoformat()

    # The sprint board itself, full width -- five columns is already a
    # tight squeeze on a laptop-width screen; splitting that same width
    # again with a side-by-side Backlog panel left every card title
    # wrapping character-by-character in practice, not just word-by-word.
    # The Product Backlog panel goes full-width below instead (see the
    # bottom of this block) so both get the room an expander's title
    # actually needs. Wrapped in a keyed container so _BOARD_SCROLL_CSS
    # can give this specific row of columns a real minimum width and let
    # it scroll horizontally, rather than keep shrinking on a narrower
    # window -- the same fix real Kanban boards use.
    st.markdown(_BOARD_SCROLL_CSS, unsafe_allow_html=True)
    render_board_days(
        db, student, board_week_start, board,
        key_prefix="board",
    )

    st.divider()

    # Product Backlog, full width below the board -- every story currently
    # parked, any week it originally came from, grouped by epic. The Backlog is
    # folded into the Board here (reported: "backlog can fold into the board"),
    # so this is the one place parked work lives; the move control on each card
    # is exactly what "assign" means. Shared with Landon's read-only Home board
    # via render_board_backlog.
    st.markdown("**📋 Product Backlog**")
    render_board_backlog(
        db, student, board,
        key_prefix="board", board_week_start=board_week_start,
        today_iso=today_iso_for_board,
    )

# --- Review: read his work, approve it or push it back --------------------------
#
# The parent's daily job, and the first thing this hub opens on. One
# prioritized queue: what he's turned in (open and ready to grade, his answer
# under each activity), then what's overdue, then what's already been sent
# back. No scheduling board here -- rearranging days is the Board tab's job --
# so this stays a read-and-decide surface, not a planner.

if mc_view == "review":
    this_week_start = weekly.week_start()
    this_week_friday = this_week_start + timedelta(days=4)
    report = build_report(
        db, student["id"], start=this_week_start.isoformat(), end=this_week_friday.isoformat()
    )
    pulse = st.columns(3)
    pulse[0].metric("Hours this week", f"{report.total_hours:g}")
    pulse[1].metric("Days of instruction", report.instructional_days)
    pulse[2].metric("Activities logged", report.activity_count)

    # Weekly hours-gap nudge: surface under-logging here, early, instead of only
    # on the Compliance page. The pace target comes from the full-year report so
    # it matches that page's "hours/week to stay on track" figure exactly.
    _year_report = build_report(db, student["id"])
    _needed = _year_report.pace()["hours_per_week_needed"]
    if report.total_hours >= _needed:
        st.caption(
            f"✅ {report.total_hours:g} hrs logged this week — at or above the "
            f"~{_needed:g}/wk pace for 1,000. Nice."
        )
    else:
        st.caption(
            f"📊 {report.total_hours:g} hrs logged this week · aim ~{_needed:g}/wk to stay "
            "on pace for 1,000. Real-life learning (documentaries, field trips, travel "
            "days) counts — quick-log it in the **Grades & Record** tab."
        )

    # Chat with him -- auto-opens with a count when he's replied, so a message
    # waiting on you isn't missed. His side is the top of his own Home.
    render_message_thread(db, student, sender="parent")
    st.divider()

    # Reward alert: which rewards he's earned but not yet been handed --
    # reported: "i need to know as the parent when he hits one." Lives here in
    # Mission Control's review queue with the rest of what's waiting on a parent.
    render_earned_rewards(db, student)

    # His weekly reward pick, waiting on a yes/no (absent unless one's pending).
    render_weekly_reward_approval(db, student)
    st.divider()

    # The settings that used to clutter this daily view (reward goal, daily
    # rhythm, enrichment, Rewind) now live in the ⚙️ Setup tab, so Review is just
    # the queue.

    submitted_lessons = [l for l in to_review if l["status"] == "submitted"]
    submitted_lessons.sort(key=lambda l: (l.get("metadata") or {}).get("planned_for") or "")
    overdue = [
        l for l in to_review if l["status"] == "planned" and _needs_attention(l, today_iso)
    ]
    overdue.sort(key=lambda l: (l.get("metadata") or {}).get("planned_for") or "")
    # Planned but not yet due and not parked -- his week, still ahead of him.
    # Kept reachable (a Life Skills lesson logs its hours from here, and you
    # can preview or grade-ahead anything) but tucked below the work that's
    # actually waiting, not spread across a five-column day board the way the
    # old page did it.
    planned_ahead = [
        l for l in to_review
        if l["status"] == "planned"
        and not _needs_attention(l, today_iso)
        and not weekly.is_backlogged(l, today_iso)
    ]
    planned_ahead.sort(key=lambda l: (l.get("metadata") or {}).get("planned_for") or "")
    sent_back = [l for l in to_review if l["status"] == "needs_revision"]
    travel_waiting = [t for t in travel_to_review if t["status"] == "submitted"]
    travel_sent_back = [t for t in travel_to_review if t["status"] == "needs_revision"]

    submitted_steps = db.submitted_project_steps(student["id"])
    submitted_skills = db.submitted_life_skills(student["id"])
    waiting_count = (
        len(submitted_lessons) + len(travel_waiting)
        + len(submitted_steps) + len(submitted_skills)
    )
    st.markdown(f"### ✅ Turned in — waiting on you ({waiting_count})")
    if (
        not submitted_lessons and not travel_waiting
        and not submitted_steps and not submitted_skills
    ):
        st.success("Nothing turned in to grade right now.")
    else:
        st.caption(
            "Each row shows its subject and a quick summary. **✅ Approve** a Khan "
            "card right here (nothing to hand-grade); **Open** a graded lesson to read "
            "his work; **↩︎ Send back** any of it in one tap."
        )
        # Clear a whole batch of Khan cards at once -- the Khan-heavy week's fast
        # path. Only Khan cards qualify (a graded Tier-1 lesson needs reading, so
        # it's never swept into a bulk approve). Shown once there are at least two.
        khan_waiting = [l for l in submitted_lessons if l["agent"] == "khan"]
        if len(khan_waiting) >= 2:
            if st.button(
                f"⚡ Approve all {len(khan_waiting)} Khan cards",
                key="mc_approve_all_khan", width="stretch",
                help="Logs each card's hours and files it, using his entered scores.",
            ):
                for lesson in khan_waiting:
                    quick_approve_khan(db, student, lesson)
                st.toast(f"Approved {len(khan_waiting)} Khan cards ✅")
                st.rerun()
        # One thing waiting takes no click -- open it. A queue of several stays
        # collapsed to summary bars so it's scannable, the reported ask: "expand
        # and collapse to see just the bar level summary when closed and expand
        # when time to review."
        auto_open = waiting_count == 1
        for entry in travel_waiting:
            _render_travel_review_card(entry, open=auto_open)
        for lesson in submitted_lessons:
            _render_review_card(lesson, today_iso, open=auto_open)
        # Big Project steps he's submitted are reviewed on the Big Projects page
        # (where the project and its whole checklist live); surface the prompt
        # here so "needs review" isn't buried on another tab, then link out to
        # the actual Approve / Send-back controls.
        if submitted_steps:
            with st.container(border=True):
                st.markdown(f"**🏗️ {len(submitted_steps)} project step(s) turned in**")
                for step in submitted_steps:
                    project_title = step.get("project_title") or "Big Project"
                    st.markdown(f"- {md(step['title'])} — *{md(project_title)}*")
                st.page_link(
                    "pages/7_Big_Projects.py",
                    label="Review them in Big Projects",
                    icon="🏗️",
                )
        # Life skills he's marked done are approved right here, inline -- the
        # same Approve / Send-back shape a turned-in lesson gets, so grading a
        # life skill isn't a hop out to another page (reported: standardize it).
        if submitted_skills:
            st.markdown("**🛠️ Life skills turned in**")
            for skill in submitted_skills:
                render_life_skill_review_card(db, skill)

    if overdue:
        st.divider()
        st.markdown(f"### ⚠️ Overdue — not turned in yet ({len(overdue)})")
        st.caption(
            "Past their day and still not handed in. Open one to nudge him, "
            "reschedule it, park it in the Backlog, or skip it."
        )
        for lesson in overdue:
            _render_review_card(lesson, today_iso)

    if sent_back or travel_sent_back:
        st.divider()
        st.markdown(
            f"### ↩️ Sent back — waiting on him ({len(sent_back) + len(travel_sent_back)})"
        )
        st.caption(
            "You've returned these. Nothing to do until he revises and turns them in again."
        )
        for entry in travel_sent_back:
            _render_travel_review_card(entry)
        for lesson in sent_back:
            _render_review_card(lesson, today_iso)

    if planned_ahead:
        st.divider()
        st.markdown(f"### 📅 Planned — not turned in yet ({len(planned_ahead)})")
        st.caption(
            "Scheduled and still ahead of him. Open one to preview it, log a Life "
            "Skills lesson's hours, or move it. Rearranging the week itself lives "
            "on the **📋 Board** tab."
        )
        for lesson in planned_ahead:
            _render_review_card(lesson, today_iso)

    if lesson_backlog:
        st.divider()
        st.info(
            f"🗄️ {len(lesson_backlog)} lesson(s) parked in the Backlog — see the "
            "**🗄️ Backlog** tab."
        )

# --- Plan a lesson: pick a topic per subject, generate the whole series ---------
#
# Replaced the old day-by-day "Plan next week" batch planner entirely (reported:
# "remove that 100% ... have the new plan a lesson to be in mission control and
# broken out for each subject"). A parent picks one subject, chooses the topic,
# and one click generates the whole topic as a multi-day series with no calendar
# days to assign -- `render_subject_plan_panel` is the same panel each subject
# page used to carry, now consolidated here so planning lives in one place.

if mc_view == "plan":
    plan_api_ok = api_status_banner()

    # Three sibling containers, one per job, each collapsing on its own so the
    # screen stays scannable (reported: "organize that plan a lesson screen, its a
    # disaster. also move khan to top."). Streamlit forbids nested expanders, so
    # inside each container the sub-tools are plain markdown sections, not
    # expanders. Khan is the content backbone, so it leads and opens by default.

    # ── 🅰️ Khan Academy: load courses, schedule them, track them. ──
    with st.expander("🅰️ Khan Academy — load & schedule courses", expanded=True):
        # Time-sensitive parent action; renders nothing when no claims are pending.
        render_khan_mastery_confirmations(db, student)

        st.markdown("#### 📥 Load a course")
        st.caption("Paste a whole course at once — its units and lessons become cards.")
        render_khan_course_importer(db, student)

        st.caption(
            "📊 Track progress & schedule units in **🎓 Course records** (button up top)."
        )

        # Occasional / override tools, hidden behind a toggle so the everyday view
        # is just "load a course." Once courses are loaded these are rarely needed
        # (reported: "start fresh ... can be hidden ... we're fully loaded and won't
        # be clearing it out").
        st.divider()
        if st.checkbox("⚙️ More Khan tools", key="khan_more_tools"):
            st.markdown("**✨ Spin off a Compass lesson** from a Khan skill")
            render_khan_spinoff_tool(db, student)
            st.divider()
            st.markdown("**📊 Record a score by hand** (override, e.g. after the fact)")
            render_khan_score_recorder(db, student)
            st.divider()
            st.markdown("**🧹 Start fresh** — clear the board + backlog to reload clean")
            render_khan_clear_control(db, student)

    # ── ✍️ Write a Compass lesson: AI-written lessons, full or lightning-quick. ──
    with st.expander("✍️ Write a Compass lesson"):
        st.markdown("#### 📖 Full lesson — a topic as a multi-day series")
        st.caption(
            "Pick a subject and topic; Compass writes day-sized lessons into the "
            "**Board's Backlog** to assign."
        )
        _PLAN_SUBJECTS = {
            "math": "📐 Math", "science": "🔬 Science",
            "english": "📖 English", "history": "🏛️ History",
        }
        plan_subject = st.selectbox(
            "Subject", list(_PLAN_SUBJECTS),
            format_func=lambda k: _PLAN_SUBJECTS[k], key="plan_subject_select",
        )
        render_subject_plan_panel(db, student, plan_subject, api_ok=plan_api_ok)

        st.divider()
        st.markdown("#### ⚡ Lightning lesson — one quick single topic")
        render_lightning_lesson_panel(db, student)

        st.divider()
        st.markdown("#### 📌 Quick card — for anything, your call on XP")
        render_quick_card_form(db, student)

    # ── 🗓️ Balance the week: spread the backlog across days. ──
    with st.expander("🗓️ Balance the week"):
        st.caption("Spread the backlog across days, capped per day.")
        render_week_planner(db, student)


# --- Course records: progress, the report card, then the hours ledger -----------
#
# Everything about "how is he doing and what has he done" lives here now, in one
# view reached from the button row (reported: "course records should be in the
# lower grouping of buttons and grades and records should live in there"):
#   1. Course progress -- every loaded Khan course by unit, collapsible.
#   2. Report card -- his numbers, editable, each subject its own collapsible row.
#   3. The instructional record -- the hours ledger + hand-logging.
# The formal grades-6-12 credit-documentation packets (transcripts, docx export)
# are their own heavier page, linked at the bottom.

if mc_view == "records":
    st.markdown("### 🎓 Grades & Record")
    st.caption(
        "His grades, course progress, and every logged hour — in three tabs so each "
        "is easy to find."
    )
    # The full Course Records page (add a course, write its documentation, and
    # issue credit) is a separate heavier page. It used to be reachable only from
    # a single link buried at the very bottom of this view, labelled "Credit
    # documentation" so nothing said "course records" at all -- reported directly:
    # "theres no button to get to course record. it buried in credit documentation
    # & transcript." This is that button, up top where it's actually found.
    if st.button(
        "📂 Open Course Records — add a course & issue credit →",
        key="records_to_course_records_top",
        type="primary",
        width="stretch",
    ):
        st.switch_page("pages/13_Course_Records.py")
    grades_tab, progress_tab, hours_tab = st.tabs(
        ["📊 Grades", "📈 Course progress", "🗂️ Hours & log"]
    )

    # --- Grades: the report card, score logging, and auto-graded spelling -------
    with grades_tab:
        st.caption(
            "The same numbers he sees. Open a subject to read every graded item that "
            "made up its grade (worst first), and override a subject's grade by hand "
            "at the bottom of each if a number needs it."
        )
        render_report_card(db, student, for_parent=True)
        with st.expander("📊 Log a Khan quiz / test score into a grade"):
            render_khan_grade_logger(db, student)
        # Spelling is auto-graded (nothing hits the review queue), so its grade,
        # daily flow, and shaky words live here. Renders nothing unless it's on.
        if spelling.is_enabled(db):
            st.divider()
            render_spelling_review(db, student)

    # --- Course progress: every loaded course, by unit --------------------------
    with progress_tab:
        st.caption(
            "Every loaded course by unit: progress, real Khan scores, and what needs "
            "you. Filter by course, and schedule a unit (or everything) right here — "
            "each unit collapses on its own; open one to schedule it."
        )
        render_khan_course_tracker(db, student)

    # --- Hours & log: the instructional record ----------------------------------
    with hours_tab:
        st.caption(
            "Every hour that counts toward the 1,000-hour floor. Agent lessons land "
            "here automatically; log anything else by hand, then scan or filter the "
            "whole record below."
        )
        with st.container(border=True):
            render_quick_log(db, student)

        with st.expander("➕ Log an activity by hand"):
            with st.form("manual_log", clear_on_submit=True):
                columns = st.columns([2, 1, 1])
                title = columns[0].text_input("What was it?")
                occurred_on = columns[1].date_input("Date", value=date.today())
                minutes = columns[2].number_input(
                    "Total minutes", min_value=5, max_value=600, value=60, step=15
                )

                columns = st.columns([1, 1, 2])
                tier = columns[0].selectbox(
                    "Tier", config.TIERS,
                    format_func=lambda t: config.tier_label(t, student["name"]),
                )
                primary = columns[1].selectbox("Primary subject", SUBJECT_KEYS, format_func=label)
                location = columns[2].text_input("Location (optional)")

                description = st.text_area("Description", height=80)

                st.markdown("**Subject credit**")
                st.caption(
                    "Leave a subject at 0 to skip it. The primary subject is filled in for you."
                )
                credits: dict[str, int] = {}
                credit_columns = st.columns(3)
                for index, subject_key in enumerate(SUBJECT_KEYS):
                    with credit_columns[index % 3]:
                        credits[subject_key] = st.number_input(
                            label(subject_key),
                            min_value=0,
                            max_value=600,
                            value=0,
                            step=15,
                            key=f"manual_credit_{subject_key}",
                        )

                if st.form_submit_button("Log it", type="primary") and title.strip():
                    selected = {k: v for k, v in credits.items() if v > 0}
                    if primary not in selected:
                        selected[primary] = int(minutes)
                    db.log_activity(
                        student_id=student["id"],
                        title=title.strip(),
                        tier=tier,
                        primary_subject=primary,
                        minutes=int(minutes),
                        subject_credits=selected,
                        occurred_on=occurred_on.isoformat(),
                        description=description.strip(),
                        source="manual",
                        location=location.strip(),
                    )
                    st.success("Logged.")
                    st.rerun()

        st.markdown("#### 🔎 Review the record")
        st.caption("Filter by dates, subject, and type, then scan or delete any entry.")

        # Default to the whole school year so the record opens as the full picture to
        # narrow, not a 30-day slice. Date range drives which entries the subject/type
        # filters are built from, so the options always match what's on screen.
        _sy_start, _sy_end = db.school_year_bounds()
        date_cols = st.columns(2)
        start = date_cols[0].date_input(
            "From", value=date.fromisoformat(_sy_start), key="rec_from"
        )
        end = date_cols[1].date_input("To", value=date.today(), key="rec_to")

        in_range = db.list_activities(
            student["id"], start=start.isoformat(), end=end.isoformat()
        )

        # Subject and type options are built from what's actually in the range, so a
        # parent never picks a filter that returns nothing.
        subject_set: set[str] = set()
        for activity in in_range:
            subject_set.update(activity["credits"].keys())
            if activity.get("primary_subject"):
                subject_set.add(activity["primary_subject"])
        subject_options = ["All subjects"] + sorted(subject_set, key=label)
        source_options = ["All types"] + sorted({a["source"] for a in in_range if a.get("source")})

        filter_cols = st.columns(2)
        subject_pick = filter_cols[0].selectbox(
            "Subject", subject_options,
            format_func=lambda s: s if s == "All subjects" else label(s),
            key="rec_subject",
        )
        type_pick = filter_cols[1].selectbox(
            "Type", source_options,
            format_func=lambda s: s if s == "All types" else _record_source_label(s),
            key="rec_type",
        )
        # A live selection can outlive the option that produced it (change the dates and
        # the old pick may be gone); fall back to "all" so the list never blanks out.
        if subject_pick not in subject_options:
            subject_pick = "All subjects"
        if type_pick not in source_options:
            type_pick = "All types"

        def _matches(activity: dict) -> bool:
            if subject_pick != "All subjects":
                subs = set(activity["credits"].keys())
                if activity.get("primary_subject"):
                    subs.add(activity["primary_subject"])
                if subject_pick not in subs:
                    return False
            if type_pick != "All types" and activity.get("source") != type_pick:
                return False
            return True

        activities = [a for a in in_range if _matches(a)]

        if not activities:
            st.info("Nothing matches these filters.")
        else:
            total = sum(a["minutes"] for a in activities)
            metrics = st.columns(3)
            filtered_note = "" if len(activities) == len(in_range) else f" of {len(in_range)}"
            metrics[0].metric(f"Activities{filtered_note}", len(activities))
            metrics[1].metric("Hours", round(total / 60, 1))
            metrics[2].metric("Days", len({a["occurred_on"] for a in activities}))

            # Which activities came from approving a lesson that's now completed --
            # those are the ones a parent can "reopen" (undo the approval) right
            # from the record, instead of hunting for the card in the completed-
            # lessons list below. One query, built into a set.
            completed_lesson_ids = {
                lesson["id"] for lesson in db.lessons_by_status(student["id"], ("completed",))
            }
            for activity in activities:
                reopenable = activity.get("lesson_id") in completed_lesson_ids
                with st.container(border=True):
                    columns = st.columns([4, 1, 1] if reopenable else [5, 1])
                    where = f" · {activity['location']}" if activity["location"] else ""
                    columns[0].markdown(
                        f"**{activity['occurred_on']} — {md(activity['title'])}** "
                        f"({activity['minutes']} min){where}"
                    )
                    columns[0].caption(
                        f"{_record_source_label(activity['source'])} · "
                        f"{config.tier_label(activity['tier'], student['name'])}"
                    )
                    if activity["description"]:
                        columns[0].caption(md(activity["description"]))
                    credit_summary = " · ".join(
                        f"{label(s)} {m}m" for s, m in activity["credits"].items()
                    )
                    columns[0].markdown(
                        f"<small>Credit: {credit_summary}</small>", unsafe_allow_html=True
                    )
                    # Approved by mistake and it still needs doing? Reopen it right
                    # here -- removes these hours and puts the card back on today's
                    # board. Reported: "i dont see where i can adjust a completed
                    # record?" Only shows for an entry that came from a completed
                    # lesson; Delete (hours only) stays for everything.
                    if reopenable:
                        if columns[1].button(
                            "↩️ Reopen", key=f"reopen_act_{activity['id']}",
                            help="Put the lesson back on today's board to redo — "
                                 "this removes these logged hours.",
                        ):
                            lid = activity["lesson_id"]
                            db.reopen_lesson(lid)
                            landing = weekly.next_school_day()
                            db.reschedule_lesson(lid, landing.isoformat())
                            st.toast(
                                f"↩️ Reopened — it's on the board for "
                                f"{landing.strftime('%a %b %-d')}. Use 📅 on the card to "
                                "move it to any day."
                            )
                            st.rerun()
                        delete_col = columns[2]
                    else:
                        delete_col = columns[1]
                    if delete_col.button("Delete", key=f"del_act_{activity['id']}"):
                        db.delete_activity(activity["id"])
                        st.rerun()

        st.divider()
        show_history = st.checkbox("Also show completed and skipped lessons")
        if show_history:
            st.markdown(f"**Completed & skipped** ({len(history)})")
            if not history:
                st.caption("Nothing logged yet.")
            for lesson in history:
                _render_review_card(lesson, today_iso)

    st.divider()
    st.caption(
        "Course descriptions, goals, the 150-hour-per-credit log, issuing credit, "
        "and the downloadable transcript packet all live on the **Course Records** "
        "page — the button is at the top of this view."
    )
    if st.button(
        "📂 Open Course Records →", key="records_to_credit_docs", width="stretch"
    ):
        st.switch_page("pages/13_Course_Records.py")


# --- Setup: the settings and occasional tools, out of the daily way ------------
#
# Everything configuration-y that used to clutter the Review view lives here now:
# set it once and forget it. Keeps the daily surfaces (Review, Board, Course
# records) to just what a parent acts on every day. The set-once admin pages
# that used to sit in the top hub row (Profile, Compliance, Spend) are gathered
# here too, since they're all "set it and forget it" rather than daily work.

if mc_view == "setup":
    st.markdown("### ⚙️ Setup")
    st.caption("Settings and occasional tools — mostly set-once-and-forget.")

    st.markdown("#### 🗂️ Parent pages")
    st.caption("The set-once admin pages, out of the sidebar and gathered here.")
    _admin_cols = st.columns(3)
    if _admin_cols[0].button("🧑‍🎓 Profile", width="stretch", key="setup_profile"):
        st.switch_page("pages/12_Student_Profile.py")
    if _admin_cols[1].button("📋 Compliance", width="stretch", key="setup_compliance"):
        st.switch_page("pages/11_Compliance.py")
    if _admin_cols[2].button("💵 Spend", width="stretch", key="setup_costs"):
        st.switch_page("pages/15_Model_Costs.py")
    st.divider()

    with st.expander("🎁 Weekly reward — set the goal, reward & holiday weeks"):
        render_xp_reward_editor(db)

    with st.expander("🎯 Daily rhythm — what counts as a full day"):
        render_day_target_editor(db)

    with st.expander("🔤 Spelling — a daily word card + weekly quiz (auto)"):
        render_spelling_settings(db, student)

    with st.expander("🎨 Enrichment — art, music & movement activities"):
        render_art_card_generator(db, student)
        st.divider()
        render_art_gallery(db, student)
        st.divider()
        render_enrichment_generator(db, student)

    with st.expander("🔁 Rewind — build a review from finished lessons"):
        render_rewind_generator(db, student)
