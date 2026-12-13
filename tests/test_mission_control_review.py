"""Mission Control's Review tab (and its Backlog/Record neighbours): the
parent's read-and-decide queue. What he's turned in shows open and ready
to grade; overdue, sent-back, and still-planned work sit in their own
quieter sections below; and once a lesson's whole week has elapsed it drops
out to the Backlog entirely.

Uses real day offsets from `date.today()` rather than a fixed calendar
date -- the page itself calls `date.today()` directly (not through a
patchable module function), so pinning "today" would mean monkeypatching
the page's own script namespace, which AppTest doesn't expose. Relative
dates sidestep that entirely.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import streamlit as st
from streamlit.testing.v1 import AppTest

import compass.ui as ui
from compass import config, weekly
from compass.storage.db import Database

REPO_ROOT = Path(__file__).resolve().parent.parent
HOME_PATH = str(REPO_ROOT / "Home.py")
MISSION_CONTROL_PATH = str(REPO_ROOT / "pages" / "14_Mission_Control.py")


def _open_review_tab(monkeypatch, db_path):
    # get_db() is @st.cache_resource -- a global, process-wide cache keyed on
    # nothing but the function itself. Real deployments want exactly that (one
    # shared DB connection for every browser session); a test suite that opens
    # a fresh tmp_path DB per test does not, or the second test onward just
    # keeps talking to the first test's (now-closed) database.
    st.cache_resource.clear()
    monkeypatch.setattr(config, "DEFAULT_DB_PATH", db_path)
    at = AppTest.from_file(HOME_PATH)
    at.session_state["parent_unlocked"] = True
    at.run(timeout=30)
    at.switch_page(MISSION_CONTROL_PATH)
    at.run(timeout=30)
    assert not at.exception, [e.message for e in at.exception]
    # The workflow surfaces are a button row now, not tabs, and only the active
    # view's content renders. Review is the default view, so its content is
    # already on the page -- `at` itself stands in for the old "review tab".
    return at, at


def _switch_view(at, view_key):
    """Click one of Mission Control's view buttons (review/board/plan/record/
    grades) and return the app, now showing only that view's content -- the
    button-row replacement for the old st.tabs selection."""
    button = [b for b in at.button if (b.key or "") == f"mc_viewbtn_{view_key}"][0]
    button.click().run()
    return at


def _review_label(at):
    """The review view button's label -- carries the count that used to sit on
    the tab (e.g. '✅ Review (1)')."""
    return [b for b in at.button if (b.key or "") == "mc_viewbtn_review"][0].label


def _review_tab(at):
    return _switch_view(at, "review")


def _backlog_tab(at):
    # The Backlog folded into the Board view -- its parked-work sections render
    # below the sprint board there now, so "the backlog" is the Board view.
    return _switch_view(at, "board")


def _md(tab):
    return [m.value for m in tab.markdown]


# --- the queue: turned in, overdue, sent back, still planned --------------------


def test_mission_control_hub_gathers_the_parent_admin_pages(monkeypatch, tmp_path):
    """Every parent-admin page folds off the sidebar into Mission Control, and
    each is hidden from the sidebar for both of you -- the sidebar is just the
    student's own subjects now. The old top "hub" row is gone: Course records is
    a workflow view button, and the set-once admin pages (Profile, Compliance,
    Spend) are gathered under the Setup view."""
    db_path = tmp_path / "hub.db"
    db = Database(db_path)
    db.ensure_default_student()
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    button_keys = {b.key or "" for b in at.button}
    # Course records is one of the workflow view buttons now.
    assert "mc_viewbtn_records" in button_keys, "no Course records view button"
    # Profile / Compliance / Spend live under Setup now.
    setup = _switch_view(at, "setup")
    setup_keys = {b.key or "" for b in setup.button}
    for key in ("setup_profile", "setup_compliance", "setup_costs"):
        assert key in setup_keys, f"no {key} button under Setup"
    for slug in ("Course_Records", "Student_Profile", "Compliance", "Model_Costs"):
        assert slug in ui._FOLDED_IN_PAGES, f"{slug} must be hidden from the sidebar"
    # Mission Control itself stays reachable in the sidebar (parent-only).
    assert ui._PARENT_ONLY_PAGES == ("Mission_Control",)


def test_grades_are_a_view_in_mission_control_with_the_override_editor(monkeypatch, tmp_path):
    """Reported: "how can the parent edit/review these grades ... this should
    live in mission control." Grades are one of the view buttons now, and the
    view carries the full report card -- including the per-subject hand-set
    override form that is how a parent edits a grade."""
    db_path = tmp_path / "grades.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Fractions", payload={"title": "Fractions", "activities": []},
    )
    db.record_quiz_result(lid, student["id"], 2, 5, False)  # a low quiz -> a real grade
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    assert any((b.key or "") == "mc_viewbtn_records" for b in at.button), "no Course records view button"

    grades = _switch_view(at, "records")
    markdowns = " ".join(m.value for m in grades.markdown)
    assert "Grades & Record" in markdowns  # the records view heading (report card is in the Grades tab)
    # The subject-level override form (how a parent edits a grade) is present.
    assert any((b.key or "") == "grade_override_input_math" for b in grades.number_input)


def test_a_parent_can_re_grade_a_hand_in_from_the_grades_view(monkeypatch, tmp_path):
    """Per-activity grade editing, reported: "i should have control on edit
    activity grading when needed." Each hand-in item on the report card has an
    ✏️ that re-picks its verdict -- here, bumping a "not yet" hand-in up to
    "solid" and confirming the recorded verdict changed."""
    db_path = tmp_path / "grades.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = db.save_lesson(
        student_id=student["id"], agent="english", subject="english", topic="t",
        title="Essay", payload={"title": "Essay", "activities": []},
    )
    db.record_assessment(lid, config.ASSESSMENT_NOT_YET, "")
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    _switch_view(at, "records")

    verdict_key = f"grade_item_verdict_english_{lid}"
    sel = [s for s in at.selectbox if s.key == verdict_key]
    assert sel, "the hand-in item must offer a verdict re-pick"
    sel[0].set_value(config.ASSESSMENT_SOLID).run()

    save = [b for b in at.button if b.key == f"grade_item_save_english_{lid}"][0]
    save.click().run()

    db = Database(db_path)
    lesson = db.get_lesson(lid)
    db.close()
    assert lesson["metadata"]["assessment_result"]["verdict"] == config.ASSESSMENT_SOLID


def test_a_parent_can_re_grade_one_activity_from_the_grades_view(monkeypatch, tmp_path):
    """New fixed shape: each activity is its own graded line on the report card,
    re-gradeable on its own -- the editor keys in the activity index so bumping
    one activity's verdict leaves the other untouched."""
    db_path = tmp_path / "grades.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = db.save_lesson(
        student_id=student["id"], agent="english", subject="english", topic="t",
        title="Essay",
        payload={"title": "Essay", "activities": [
            {"title": "Draft", "answer": "…"},
            {"title": "Revise", "answer": "…"},
        ]},
    )
    db.record_activity_grade(lid, 0, config.ASSESSMENT_NOT_YET)
    db.record_activity_grade(lid, 1, config.ASSESSMENT_SOLID)
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    _switch_view(at, "records")

    # Activity 0's item keys in the activity index; bump it up to solid.
    verdict_key = f"grade_item_verdict_english_{lid}_0"
    sel = [s for s in at.selectbox if s.key == verdict_key]
    assert sel, "the per-activity item must offer its own verdict re-pick"
    sel[0].set_value(config.ASSESSMENT_SOLID).run()
    [b for b in at.button if b.key == f"grade_item_save_english_{lid}_0"][0].click().run()

    db = Database(db_path)
    results = db.get_lesson(lid)["metadata"]["activity_results"]
    db.close()
    assert results["0"]["verdict"] == config.ASSESSMENT_SOLID  # changed
    assert results["1"]["verdict"] == config.ASSESSMENT_SOLID  # untouched


def test_a_submitted_lesson_surfaces_open_in_waiting_on_you(monkeypatch, tmp_path):
    """A turned-in lesson is the whole point of the queue: it shows in the
    "waiting on you" section as a collapsible card whose bar carries the
    badge and title. With just one thing waiting it starts expanded, so
    grading the sole item still takes no extra click."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = db.save_lesson(
        student_id=student["id"], agent="science", subject="science", topic="t",
        title="Turned in", payload={"title": "Turned in", "activities": []},
    )
    db.submit_lesson(lid)
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    assert _review_label(at) == "✅ Review (1)"
    markdowns = _md(review_tab)
    assert any("Turned in — waiting on you" in m and "(1)" in m for m in markdowns)
    # The card is now an action row: subject chip + title, with its own Open and
    # Send-back buttons on the bar. The title and subject show in the row markdown.
    assert any("Turned in" in m for m in markdowns)
    assert any("Science" in m for m in markdowns)  # the subject chip
    keys = [b.key for b in review_tab.button]
    assert f"reviewtoggle_{lid}" in keys   # the Open/Close toggle
    assert f"quicksb_{lid}" in keys        # one-tap Send back
    # A graded (non-Khan) lesson gets no one-tap approve -- it must be opened to grade.
    assert f"quickappr_{lid}" not in keys


def test_a_submitted_card_can_be_sent_back_not_hard_deleted(monkeypatch, tmp_path):
    """Reported: a Khan card submitted by mistake (never actually worked on) was
    hard-deleted via "Remove" and lost for good. A submitted card now offers a
    non-destructive "send back to him" (-> needs_revision), and the hard delete
    sits behind a confirm checkbox so it can't be a one-tap slip."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = db.save_lesson(
        student_id=student["id"], agent="khan", subject="health", topic="Happiness",
        title="Happiness — Wireless Philosophy",
        payload={"title": "Happiness — Wireless Philosophy", "activities": []},
        metadata={"source": "khan"},
    )
    db.submit_lesson(lid)
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    button_keys = {b.key or "" for b in at.button}
    checkbox_keys = {c.key or "" for c in at.checkbox}
    assert f"sendback_{lid}" in button_keys, "a submitted card should offer send-back"
    assert f"remove_confirm_{lid}" in checkbox_keys, "the delete should be confirm-gated"

    at.button(key=f"sendback_{lid}").click().run()
    assert not at.exception, [e.message for e in at.exception]

    db2 = Database(db_path)
    got = db2.get_lesson(lid)
    db2.close()
    assert got is not None, "send-back must NOT delete the card"
    assert got["status"] == "needs_revision", "send-back returns it to him for a redo"


def test_the_waiting_bar_summarizes_hand_ins_and_quiz(monkeypatch, tmp_path):
    """The collapsed bar has to be worth scanning: it carries a quick read of
    what's inside -- how many hand-ins wait, and the quiz score -- so a parent
    can triage the queue without opening every card."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    payload = {
        "title": "Big one",
        "activities": [
            {"title": "Essay", "kind": "writing", "minutes": 30,
             "requires_written_response": True},
        ],
        "quiz": [{"question": "Q", "choices": ["a", "b"], "correct_index": 0}],
    }
    lid = db.save_lesson(
        student_id=student["id"], agent="english", subject="english", topic="t",
        title="Big one", payload=payload,
        metadata={"quiz_result": {"correct": 4, "total": 5, "passed": True}},
    )
    db.submit_lesson(lid)
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    # The quick-read summary now sits in the row's caption line, not an expander label.
    captions = " ".join(c.value for c in review_tab.caption)
    assert "1 hand-in" in captions
    assert "quiz 4/5" in captions


def test_an_overdue_this_week_lesson_shows_in_the_overdue_section(monkeypatch, tmp_path):
    """Overdue but still within its own week: waiting on you, in its own
    section. Monday has no earlier day in its own week to build this case
    from, so the assertion only runs when today isn't a Monday."""
    today = date.today()
    week_start = today - timedelta(days=today.weekday())
    if week_start >= today:  # a Monday -- nothing earlier this week to be overdue
        return
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Overdue this week", payload={"title": "Overdue this week", "activities": []},
        metadata={"planned_for": week_start.isoformat(), "week_start": week_start.isoformat()},
    )
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    assert any("Overdue — not turned in yet" in m and "(1)" in m for m in _md(review_tab))
    labels = [e.label for e in review_tab.expander]
    assert any("overdue" in l and "Overdue this week" in l for l in labels)


def test_a_fully_elapsed_week_lesson_drops_to_backlog_not_the_queue(monkeypatch, tmp_path):
    """Once a lesson's whole week has come and gone without being turned in,
    it's no longer just overdue -- it's pulled out of his own view entirely
    and held in the Backlog until a parent moves it to a new day. The Review
    tab only notes the count; the card itself lives on the Backlog tab."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    today = date.today()
    week_start = today - timedelta(days=today.weekday())
    db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Backlogged lesson", payload={"title": "Backlogged lesson", "activities": []},
        metadata={
            "planned_for": (week_start - timedelta(days=7)).isoformat(),
            "week_start": (week_start - timedelta(days=7)).isoformat(),
        },
    )
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    assert not any("Overdue — not turned in yet" in m for m in _md(review_tab))
    assert any("1 lesson(s) parked in the Backlog" in i.value for i in review_tab.info)
    assert not any("Backlogged lesson" in (e.label or "") for e in review_tab.expander)
    assert any("Backlogged lesson" in (e.label or "") for e in _backlog_tab(at).expander)


def test_a_planned_ahead_lesson_shows_in_the_planned_section(monkeypatch, tmp_path):
    """Scheduled and still ahead of him -- kept reachable (to preview, log,
    or move) in the quieter 'Planned' section, not spread across a day
    board."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    future = date.today() + timedelta(days=2)
    db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Coming up", payload={"title": "Coming up", "activities": []},
        metadata={"planned_for": future.isoformat(), "week_start": weekly.week_start(future).isoformat()},
    )
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    assert any("Planned — not turned in yet" in m and "(1)" in m for m in _md(review_tab))
    assert any("Coming up" in (e.label or "") for e in review_tab.expander)


def test_sending_a_planned_lesson_to_backlog_from_the_queue(monkeypatch, tmp_path):
    """The manual send-to-backlog move: park a lesson whenever a parent
    decides, not only once its week has run out. Offered on the still-open
    (planned/overdue) cards via the shared move control."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    future = date.today() + timedelta(days=2)
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Parked on purpose", payload={"title": "Parked on purpose", "activities": []},
        metadata={"planned_for": future.isoformat(), "week_start": weekly.week_start(future).isoformat()},
    )
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    assert any("Parked on purpose" in (e.label or "") for e in review_tab.expander)

    review_tab.button(key=f"move_lesson_{lesson_id}_send_to_backlog").click().run()
    review_tab = _review_tab(at)

    assert any("1 lesson(s) parked in the Backlog" in i.value for i in review_tab.info)
    assert not any("Parked on purpose" in (e.label or "") for e in review_tab.expander)
    # It's parked now -- the Board view's button carries the count (the Backlog
    # folded into the Board), and its Product Backlog panel is where it lives.
    board_btn = [b for b in at.button if (b.key or "") == "mc_viewbtn_board"][0]
    assert "Backlog (1)" in board_btn.label


def test_releasing_a_backlogged_lesson_from_the_boards_product_backlog(monkeypatch, tmp_path):
    """The Backlog folded into the Board, so a parked lesson is released with
    the Board card's own move control (take-out-of-backlog), not a separate
    tab. Its own detailed reschedule flows are covered in test_this_week_page;
    here we just confirm the fold: park -> counted on the Board button ->
    released from the Board's Product Backlog."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    today = date.today()
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Parked then released", payload={"title": "Parked then released", "activities": []},
        metadata={
            "planned_for": today.isoformat(),
            "week_start": weekly.week_start(today).isoformat(),
            "held_back": True,
        },
    )
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    assert any("1 lesson(s) parked in the Backlog" in i.value for i in review_tab.info)
    board_btn = [b for b in at.button if (b.key or "") == "mc_viewbtn_board"][0]
    assert "Backlog (1)" in board_btn.label

    board = _backlog_tab(at)
    release = [
        b for b in board.button
        if b.key == f"move_board_lesson_{lesson_id}_take_out_of_backlog"
    ]
    assert release, "the Board card must offer a take-out-of-backlog control"
    release[0].click().run()

    db = Database(db_path)
    lesson = db.get_lesson(lesson_id)
    db.close()
    assert lesson["metadata"].get("held_back") is not True


def test_a_sent_back_lesson_can_still_be_rescheduled(monkeypatch, tmp_path):
    """A lesson sent back isn't closed out -- he's meant to redo it, and a
    parent might push that redo to a later day. Only 'submitted' (already
    turned in) loses the move control."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    week_start = weekly.week_start(date.today())
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Sent back for a redo", payload={"title": "Sent back for a redo", "activities": []},
        metadata={"planned_for": week_start.isoformat(), "week_start": week_start.isoformat()},
    )
    db.set_lesson_status(lesson_id, "needs_revision")
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    backlog_key = f"move_lesson_{lesson_id}_send_to_backlog"
    button = [b for b in review_tab.button if b.key == backlog_key]
    assert button, "the move control must still be offered on a needs_revision lesson"
    button[0].click().run()

    db = Database(db_path)
    lesson = db.get_lesson(lesson_id)
    db.close()
    assert lesson["metadata"].get("held_back") is True


def test_a_submitted_lesson_gets_no_move_control(monkeypatch, tmp_path):
    """A submitted lesson is already turned in and waiting on a decision --
    rescheduling it out from under that doesn't make sense, so it keeps just
    Skip/Remove."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Turned in already", payload={"title": "Turned in already", "activities": []},
    )
    db.set_lesson_status(lesson_id, "submitted")
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    move_widgets = [
        w.key for w in (list(review_tab.button) + list(review_tab.checkbox) + list(review_tab.date_input))
        if w.key and w.key.startswith(f"move_lesson_{lesson_id}_")
    ]
    assert not move_widgets, "a submitted lesson should not offer the move control"


def test_a_held_back_lesson_not_yet_due_shows_backlogged(monkeypatch, tmp_path):
    """Sent to backlog ahead of its own due date -- shown as deliberately
    parked, not misread as 'overdue' (it isn't due yet). The card lives on
    the Backlog tab."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    future = date.today() + timedelta(days=3)
    db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Parked ahead of time", payload={"title": "Parked ahead of time", "activities": []},
        metadata={
            "planned_for": future.isoformat(),
            "week_start": weekly.week_start(future).isoformat(),
            "held_back": True,
        },
    )
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    # Parked ahead of its due date: it's on the Board's Backlog (counted on the
    # Board button), and it must never be misread as 'overdue' in the review
    # queue -- it isn't due yet.
    board_btn = [b for b in at.button if (b.key or "") == "mc_viewbtn_board"][0]
    assert "Backlog (1)" in board_btn.label
    assert not any(
        "overdue" in (e.label or "") and "Parked ahead of time" in (e.label or "")
        for e in review_tab.expander
    )


# --- Travel Journal entries share the same Review queue ------------------------


def test_a_submitted_travel_entry_shows_up_waiting_on_you(monkeypatch, tmp_path):
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    db.add_travel_entry(
        student["id"], "Arizona", "2025-06-10", title="Grand Canyon",
        story="We hiked to the rim.", status="submitted",
    )
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    assert _review_label(at) == "✅ Review (1)"
    # The travel card is a collapsible expander now, same as the lesson cards;
    # its bar carries the status and the trip title.
    assert any(
        "turned in — waiting on you" in (e.label or "") and "Grand Canyon" in (e.label or "")
        for e in review_tab.expander
    ), [e.label for e in review_tab.expander]


def test_a_planned_unwritten_travel_stub_does_not_show_up(monkeypatch, tmp_path):
    """Nothing to review yet about a trip he hasn't written -- unlike an
    overdue lesson, an assigned-but-blank stub isn't itself waiting on a
    parent."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    db.add_travel_entry(student["id"], "Arizona", "2025-06-10", title="Grand Canyon", status="planned")
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    assert _review_label(at) == "✅ Review (0)"
    assert not any("Grand Canyon" in m for m in _md(review_tab))


def test_approving_a_travel_entry_completes_it_and_logs_credit(monkeypatch, tmp_path):
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    entry_id = db.add_travel_entry(
        student["id"], "Arizona", "2025-06-10", title="Grand Canyon",
        story="We hiked to the rim.", status="submitted",
    )
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    approve = [b for b in review_tab.button if b.key == f"mc_approve_travel_{entry_id}"][0]
    approve.click().run()
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    entry = db.list_travel_entries(student["id"])[0]
    activities = db.list_activities(student["id"])
    db.close()
    assert entry["status"] == "completed"
    assert len(activities) == 1
    assert activities[0]["source"] == "travel_journal"


def test_approving_a_travel_entry_with_feedback_stores_it(monkeypatch, tmp_path):
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    entry_id = db.add_travel_entry(
        student["id"], "Arizona", "2025-06-10", title="Grand Canyon",
        story="We hiked to the rim.", status="submitted",
    )
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    feedback_input = [
        w for w in review_tab.text_area if w.label == "Feedback (optional, shown to him)"
    ][0]
    feedback_input.set_value("Loved reading this one.")
    approve = [b for b in review_tab.button if b.key == f"mc_approve_travel_{entry_id}"][0]
    approve.click().run()
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    entry = db.list_travel_entries(student["id"])[0]
    db.close()
    assert entry["status"] == "completed"
    assert entry["parent_feedback"] == "Loved reading this one."


def test_sending_a_travel_entry_back_sets_needs_revision(monkeypatch, tmp_path):
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    entry_id = db.add_travel_entry(
        student["id"], "Arizona", "2025-06-10", title="Grand Canyon",
        story="We went there.", status="submitted",
    )
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    bounce = [b for b in review_tab.button if b.key == f"mc_bounce_travel_{entry_id}"][0]
    bounce.click().run()
    review_tab = _review_tab(at)

    note_input = [w for w in review_tab.text_input if w.label == "What should he fix or add?"][0]
    note_input.set_value("Add more detail.")
    send = [b for b in review_tab.button if b.label == "Send back"][0]
    send.click().run()
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    entry = db.list_travel_entries(student["id"])[0]
    db.close()
    assert entry["status"] == "needs_revision"
    assert "more detail" in entry["revision_note"]


def test_a_bogus_travel_entry_can_be_deleted_from_the_review_queue(monkeypatch, tmp_path):
    """A submitted trip to a state they never visited should be deletable right
    where it's reviewed, behind a confirm. Reported: 'how can we delete a record
    ... he submitted one that is on a state weve actually never been to.'"""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    entry_id = db.add_travel_entry(
        student["id"], "Hawaii", "2025-06-10", title="Beach week",
        story="Made this up.", status="submitted",
    )
    db.close()

    at, _review_tab_el = _open_review_tab(monkeypatch, db_path)
    # The delete is locked until the confirm box is ticked.
    assert at.button(key=f"mc_travel_del_{entry_id}").disabled
    db = Database(db_path)
    assert len(db.list_travel_entries(student["id"])) == 1  # still there
    db.close()

    at.checkbox(key=f"mc_travel_del_confirm_{entry_id}").check().run()
    at.button(key=f"mc_travel_del_{entry_id}").click().run()
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    assert db.list_travel_entries(student["id"]) == []  # gone for good
    db.close()


# --- Grades & Record: completed/skipped history behind a checkbox --------------


def test_history_stays_hidden_until_the_checkbox_is_checked(monkeypatch, tmp_path):
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Finished lesson", payload={"title": "Finished lesson", "activities": []},
    )
    db.set_lesson_status(lid, "completed")
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    assert not any("Finished lesson" in (e.label or "") for e in review_tab.expander)
    assert any("Nothing turned in to grade" in s.value for s in review_tab.success)

    # The completed/skipped history lives on the merged Grades & Record view now,
    # hidden until the checkbox there is checked.
    record = _switch_view(at, "records")
    checkbox = [c for c in record.checkbox if c.label.startswith("Also show")][0]
    checkbox.set_value(True).run()

    assert any("Finished lesson" in (e.label or "") for e in at.expander)


def test_the_record_filters_by_type(monkeypatch, tmp_path):
    """The instructional record is filterable by type (the activity's source) --
    reported: "i cant even filter by anything ... filter by ... lesson type like
    lesson or activiy or quiz or test." Picking a type narrows the list."""
    db_path = tmp_path / "rec.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    today = date.today().isoformat()
    db.log_activity(
        student_id=student["id"], title="Khan math card", tier=config.TIER_CORE,
        primary_subject="math", minutes=35, subject_credits={"math": 35},
        occurred_on=today, source="khan",
    )
    db.log_activity(
        student_id=student["id"], title="A science quiz", tier=config.TIER_CORE,
        primary_subject="science", minutes=20, subject_credits={"science": 20},
        occurred_on=today, source="quiz",
    )
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    _switch_view(at, "records")
    # The Type filter is built dynamically from the sources actually present.
    type_sel = [s for s in at.selectbox if s.key == "rec_type"][0]
    assert "📗 Khan lesson" in type_sel.options and "📝 Quiz / test" in type_sel.options

    # set_value takes the underlying option value, while .options shows the
    # format_func label.
    type_sel.set_value("quiz").run()
    assert not at.exception, [e.message for e in at.exception]
    markdowns = " ".join(m.value for m in at.markdown)
    assert "A science quiz" in markdowns
    assert "Khan math card" not in markdowns


# --- the Backlog, folded into the Board -----------------------------------------
#
# The separate Backlog tab is gone: parked work now lives in the Board view's
# Product Backlog (render_board_backlog, comprehensive across every item type --
# see test_this_week_page for that panel's own coverage). Here we only check the
# fold itself: the Board button carries the parked count, and the Board view is
# where the backlog renders.


def test_the_board_button_carries_the_backlog_count(monkeypatch, tmp_path):
    db_path = tmp_path / "backlog.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    db.add_choice_topic(student["id"], "Learn guitar chords", active=False)
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    board_btn = [b for b in at.button if (b.key or "") == "mc_viewbtn_board"][0]
    assert "Backlog (1)" in board_btn.label


def test_the_folded_backlog_renders_in_the_board_view(monkeypatch, tmp_path):
    db_path = tmp_path / "backlog.db"
    db = Database(db_path)
    db.ensure_default_student()
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    board_btn = [b for b in at.button if (b.key or "") == "mc_viewbtn_board"][0]
    assert "Backlog (0)" in board_btn.label
    # The Product Backlog panel is part of the Board view now, not its own tab.
    board = _backlog_tab(at)
    assert any("Product Backlog" in m for m in _md(board))


def test_the_review_surfaces_the_assessment_answer_sheet(monkeypatch, tmp_path):
    """The parent's grading guide (the assessment he never sees) shows in the
    review, below his work -- reported: "wheres that answer sheet for me?\""""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Coordinate Plane",
        payload={
            "title": "Coordinate Plane",
            "activities": [],
            "assessment": {
                "kind": "worksheet",
                "description": "PART A — plot (4, 6) and (-3, -7).",
                "answer_key": "A: (4, 6) is Quadrant I. (-3, -7) is Quadrant III.",
                "mastery_criteria": "All points plotted in the correct quadrant.",
            },
        },
    )
    db.submit_lesson(lid)
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    markdowns = " ".join(_md(review_tab))
    assert "For grading" in markdowns
    assert "PART A — plot (4, 6)" in markdowns
    assert "Answer key" in markdowns
    assert "Quadrant III" in markdowns
    assert "Counts as mastered when" in markdowns
    assert "correct quadrant" in markdowns


def _fixed_shape_lesson(db, student, agent="science"):
    """A new-fixed-shape lesson: two graded comprehension activities, each with
    its own answer key, neither needing a typed response (so nothing gates the
    final decision except grading the two activities)."""
    return db.save_lesson(
        student_id=student["id"], agent=agent, subject=agent, topic="t",
        title="Why the Sky Is Blue",
        payload={
            "title": "Why the Sky Is Blue",
            "activities": [
                {"title": "Explain scattering", "minutes": 15,
                 "answer": "Blue has shorter waves; shorter waves scatter more."},
                {"title": "Sunsets", "minutes": 10,
                 "answer": "More air at sunset scatters the blue away, leaving red."},
            ],
        },
    )


def test_the_review_shows_a_per_activity_answer_key_and_grade_picker(monkeypatch, tmp_path):
    """New fixed shape: each activity is graded on its own, so the review shows
    that activity's answer key and its own verdict picker inline."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = _fixed_shape_lesson(db, student)
    db.submit_lesson(lid)
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    markdowns = " ".join(_md(review_tab))
    assert "shorter waves scatter more" in markdowns  # activity 0's answer key
    assert "leaving red" in markdowns                 # activity 1's answer key
    # A verdict picker per activity.
    for index in (0, 1):
        key = f"review_{lid}_actgrade_{lid}_{index}"
        assert [r for r in at.radio if r.key == key], f"missing grade picker for activity {index}"


def test_grading_both_activities_then_approving_records_and_completes(monkeypatch, tmp_path):
    """The whole new-shape flow: grade each activity on its own, then the final
    Approve logs hours and files the lesson -- and the two verdicts are what's
    recorded, one per activity."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = _fixed_shape_lesson(db, student)
    db.submit_lesson(lid)
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    # Grade activity 0.
    at.radio(key=f"review_{lid}_actgrade_{lid}_0").set_value(config.ASSESSMENT_NAILED_IT).run()
    [b for b in at.button if b.key == f"review_{lid}_actgrade_save_{lid}_0"][0].click().run()
    # Grade activity 1.
    at.radio(key=f"review_{lid}_actgrade_{lid}_1").set_value(config.ASSESSMENT_GETTING_THERE).run()
    [b for b in at.button if b.key == f"review_{lid}_actgrade_save_{lid}_1"][0].click().run()

    db2 = Database(db_path)
    results = db2.get_lesson(lid)["metadata"]["activity_results"]
    db2.close()
    assert results["0"]["verdict"] == config.ASSESSMENT_NAILED_IT
    assert results["1"]["verdict"] == config.ASSESSMENT_GETTING_THERE

    # Both graded, so the final Approve is enabled -- it files the lesson.
    approve_key = f"FormSubmitter:review_{lid}_complete_{lid}-✅ Approve & log hours"
    [b for b in at.button if b.key == approve_key][0].click().run()
    assert not at.exception, [e.message for e in at.exception]

    db3 = Database(db_path)
    status = db3.get_lesson(lid)["status"]
    db3.close()
    assert status == "completed"


def test_approving_a_below_bar_math_quiz_does_not_record_mastery(monkeypatch, tmp_path):
    """A parent Approve on a Math skill whose latest quiz is under the mastery
    bar logs the hours and accepts the work, but must NOT silently record the
    skill as mastered -- that's how a stale "mastered at 80%" used to appear.
    Reported directly: "math should no longer be mastered if he bombs a quiz.\""""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Coordinate Plane",
        payload={"title": "Coordinate Plane", "activities": []},
        metadata={"skill_id": "coord-plane"},
    )
    # 80% quiz -- passes, but under the default 85% mastery bar. Reconcile
    # leaves it unmastered (it was never mastered).
    db.record_quiz_result(lid, student["id"], correct=4, total=5, passed=True)
    db.submit_lesson(lid)
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    approve_key = f"FormSubmitter:review_{lid}_assess_{lid}-✅ Approve & log hours"
    [b for b in at.button if b.key == approve_key][0].click().run()
    assert not at.exception, [e.message for e in at.exception]

    db2 = Database(db_path)
    row = db2.mastery_map(student["id"]).get("coord-plane", {})
    db2.close()
    assert row.get("status") == "in_progress"  # accepted, but not mastered


def test_the_override_checkbox_lets_a_parent_master_below_the_bar(monkeypatch, tmp_path):
    """The escape hatch: a parent confident despite a low quiz can tick the
    override and Approve records mastery deliberately."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Coordinate Plane",
        payload={"title": "Coordinate Plane", "activities": []},
        metadata={"skill_id": "coord-plane"},
    )
    db.record_quiz_result(lid, student["id"], correct=4, total=5, passed=True)
    db.submit_lesson(lid)
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    at.checkbox(key=f"review_{lid}_master_override_{lid}").set_value(True).run()
    approve_key = f"FormSubmitter:review_{lid}_assess_{lid}-✅ Approve & log hours"
    [b for b in at.button if b.key == approve_key][0].click().run()
    assert not at.exception, [e.message for e in at.exception]

    db2 = Database(db_path)
    row = db2.mastery_map(student["id"]).get("coord-plane", {})
    db2.close()
    assert row.get("status") == "mastered"


def test_submitted_project_steps_show_as_needs_review(monkeypatch, tmp_path):
    """A submitted Big Project step surfaces in the review tab's "waiting on
    you" section with a link out to Big Projects, so "needs review" isn't
    buried on another tab."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    pid = db.add_big_project(student_id=student["id"], title="Toy Photography", vision="v")
    step = db.add_project_step(pid, "Pick your toy and your theme", active=True)
    db.submit_project_step(step, "Red car, noir theme.")
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    assert _review_label(at) == "✅ Review (1)"
    markdowns = " ".join(_md(review_tab))
    assert "project step(s) turned in" in markdowns
    assert "Pick your toy and your theme" in markdowns


def test_submitted_life_skills_are_approved_inline_in_the_review_queue(monkeypatch, tmp_path):
    """A life skill he's marked done waits on approval right in the review
    queue, graded inline with the same Approve / Send-back a lesson gets -- no
    hop out to another page (reported: "where does the parent approval for life
    skill completion go... i dont see it" and "want to make this standardized")."""
    db_path = tmp_path / "review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    skill_id = db.add_life_skill(student["id"], "Change a tire", "Vehicle")
    db.submit_life_skill(skill_id)
    db.close()

    at, review_tab = _open_review_tab(monkeypatch, db_path)
    assert _review_label(at) == "✅ Review (1)"
    assert "Change a tire" in " ".join(_md(review_tab))

    # Approve it right here -- no navigating away.
    [b for b in at.button if b.label == "✅ Approve"][0].click().run()
    assert not at.exception, [e.message for e in at.exception]

    db2 = Database(db_path)
    row = next(s for s in db2.list_life_skills(student["id"]) if s["id"] == skill_id)
    occ = [a for a in db2.list_activities(student["id"]) if a["credits"].get("occupational_education")]
    db2.close()
    assert row["completed_on"]  # approved
    assert len(occ) == 1  # and the hours logged, from the inline Approve


def test_a_khan_card_is_approved_in_one_tap(monkeypatch, tmp_path):
    """A Khan card carries no hand-graded activity -- the quiz scored it -- so its
    whole review is a single "Approve & log hours" that completes it and logs the
    hours, with no per-activity grading step in the way."""
    from compass.agents import khan_card

    db_path = tmp_path / "khan_review.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    quiz = [{"question": "q", "choices": ["a", "b", "c", "d"],
             "correct_index": 1, "explanation": "e"}]
    lid = khan_card.create_khan_card(
        db, student, subject="math", unit="Exponents",
        url="https://khan/x", minutes=35,
        day_iso=date.today().isoformat(), quiz=quiz,
    )
    db.record_quiz_result(lid, student["id"], 4, 5, False)  # he took the quiz
    db.submit_lesson(lid)                                    # ...and turned it in
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    approve = [b for b in at.button if (b.label or "") == "✅ Approve & log hours"]
    assert approve, [b.label for b in at.button]
    approve[0].click().run()
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    lesson = db.get_lesson(lid)
    db.close()
    assert lesson["status"] == "completed"  # one tap -> approved, hours logged


def _seed_two_submitted_khan_cards(db, student):
    from compass.agents import khan_card
    quiz = [{"question": "q", "choices": ["a", "b"], "correct_index": 0, "explanation": "e"}]
    ids = []
    for unit in ("Exponents", "Decimals"):
        lid = khan_card.create_khan_card(
            db, student, subject="math", unit=unit, url="https://khan/x",
            minutes=30, day_iso=date.today().isoformat(), quiz=quiz,
        )
        db.record_quiz_result(lid, student["id"], 5, 5, True)
        db.submit_lesson(lid)
        ids.append(lid)
    return ids


def test_a_khan_card_is_approved_from_the_row_in_one_tap(monkeypatch, tmp_path):
    """Option A: with several waiting, each Khan row carries its own one-tap
    Approve on the bar -- no opening the card, no scroll dive. Only the tapped
    card is approved; the rest stay waiting."""
    db_path = tmp_path / "rowapprove.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    a, b = _seed_two_submitted_khan_cards(db, student)
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    keys = [btn.key for btn in at.button]
    assert f"quickappr_{a}" in keys and f"quickappr_{b}" in keys  # inline on each row
    [btn for btn in at.button if btn.key == f"quickappr_{a}"][0].click().run()
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    assert db.get_lesson(a)["status"] == "completed"   # the tapped one
    assert db.get_lesson(b)["status"] == "submitted"   # the other stays waiting
    db.close()


def test_approve_all_khan_clears_the_whole_batch(monkeypatch, tmp_path):
    """The Khan-heavy week's fast path: one button approves every waiting Khan
    card at once."""
    db_path = tmp_path / "approveall.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    a, b = _seed_two_submitted_khan_cards(db, student)
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    bulk = [btn for btn in at.button if btn.key == "mc_approve_all_khan"]
    assert bulk, "a batch-approve button should show when 2+ Khan cards wait"
    assert "Approve all 2 Khan cards" in (bulk[0].label or "")
    bulk[0].click().run()
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    assert db.get_lesson(a)["status"] == "completed"
    assert db.get_lesson(b)["status"] == "completed"
    db.close()


def test_the_khan_grade_logger_drops_a_score_into_a_subject_grade(monkeypatch, tmp_path):
    """Reported: driving Khan, grades were stuck because his quiz/test 100s had
    nowhere to land. The Course-records 'Log a Khan quiz/test score' form posts a
    score straight into the subject grade -- here a 100 submitted for Math."""
    import compass.gradebook as gradebook

    db_path = tmp_path / "gradelog.db"
    Database(db_path).close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    _switch_view(at, "records")

    submit = [b for b in at.button if "Add to his grade" in (b.label or "")]
    assert submit, "the Khan grade-logger form should render in Course records"
    submit[0].click().run()  # defaults: Math / Quiz / 100%
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    student = db.ensure_default_student()
    logged = [
        lesson for lesson in db.list_lessons(student["id"], agent="khan", limit=50)
        if (lesson.get("metadata") or {}).get("score_log")
    ]
    math = gradebook.subject_grade(db, student["id"], "math")
    db.close()
    assert len(logged) == 1, "the logged score should create one Khan result card"
    assert math.graded and round(
        [c for c in math.components if c.key == "quizzes"][0].percent
    ) == 100


def test_a_quick_card_can_be_deleted_from_the_board_backlog(monkeypatch, tmp_path):
    """A parent-made Quick card (rides the khan agent) can be deleted from the
    board's backlog, same as other card types -- tick it, tick the confirm, and
    the Delete button removes it for good. Reported: "i should be able to delete
    this card. i know i can delete other card types."""
    from compass.agents import khan_card

    db_path = tmp_path / "quickdelete.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = khan_card.create_khan_card(
        db, student, subject="occupational_education",
        unit="Continue the travel journal", minutes=30, day_iso=None,
        quiz=[], generate_quiz=False, no_xp=True, general_card=True,
    )
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    _switch_view(at, "board")
    # A search forces the matching backlog unit open so its cards (and the
    # delete control) actually render -- units default collapsed.
    [t for t in at.text_input if t.key == "board_backlog_search"][0].set_value("travel").run()
    for cb in at.checkbox:
        label = (cb.label or "").lower()
        if "travel" in label or "delete the ticked" in label:
            cb.set_value(True)
    at.run()
    delete = [b for b in at.button if b.label == "🗑️ Delete ticked card(s)"]
    assert delete, [b.label for b in at.button]
    delete[0].click().run()
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    gone = db.get_lesson(lid) is None
    db.close()
    assert gone, "the ticked Quick card should be deleted for good"


def test_the_open_course_nudge_expands_and_scrolls_to_it(monkeypatch, tmp_path):
    """The "Worth turning into a course" nudge's Open button expands the matching
    course card (which sits far below) and fires a one-shot scroll to it, so it no
    longer looks like nothing happened. Reported: "when i try to open a course, it
    doesnt do anything?"."""
    st.cache_resource.clear()
    db_path = tmp_path / "nudge.db"
    monkeypatch.setattr(config, "DEFAULT_DB_PATH", str(db_path))
    db = Database(db_path)
    student = db.ensure_default_student()
    start, end = db.school_year_bounds()
    db.create_course(student["id"], "8th Grade Math", "math", start, end, credit_value=1.0)
    # Enough untagged math hours (> the nudge threshold) to surface the nudge.
    db.log_activity(student["id"], "Math work", "core", "math", 25 * 60,
                    {"math": 25 * 60}, occurred_on=start)
    db.close()

    at = AppTest.from_file(HOME_PATH)
    at.session_state["parent_unlocked"] = True
    at.run(timeout=30)
    at.switch_page(str(REPO_ROOT / "pages" / "13_Course_Records.py"))
    at.run(timeout=30)

    credit = [b for b in at.button if (b.label or "").startswith("➕ Add")]
    assert credit, [b.label for b in at.button]
    credit[0].click().run(timeout=30)
    assert not at.exception, [e.message for e in at.exception]
    # the card is now expanded (its toggle reads "Hide"), and the one-shot scroll
    # flag was consumed rather than left to re-fire forever.
    assert any((b.label or "") == "Hide" for b in at.button)
    assert "_scroll_to_course" not in at.session_state

    # ...and the untagged hours are now actually credited to the course.
    db = Database(db_path)
    course = db.list_courses(db.ensure_default_student()["id"])[0]
    assert db.course_minutes(course["id"]) == 25 * 60
    db.close()


def test_reopen_a_mistakenly_approved_card_from_the_record_view(monkeypatch, tmp_path):
    """A Khan card approved by mistake can be reopened from the Record view's
    completed list: one click clears the logged hours and puts it back on today's
    board as planned. Reported: 'these records I accidentally approved and they
    still need to be done ... how do I get the khan card back ... onto his board?'"""
    import datetime

    st.cache_resource.clear()
    db_path = tmp_path / "reopen.db"
    monkeypatch.setattr(config, "DEFAULT_DB_PATH", str(db_path))
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = db.save_lesson(
        student["id"], agent="khan", subject="science", topic="t", title="Climate",
        payload={"title": "Climate"},
        metadata={"planned_for": "2026-12-12", "source": "khan"},
    )
    db.mark_student_done(lid)
    db.log_activity(student_id=student["id"], title="Climate", tier="core",
                    primary_subject="science", minutes=40,
                    subject_credits={"science": 40}, occurred_on="2026-12-12",
                    source="khan", lesson_id=lid)
    assert db.get_lesson(lid)["status"] == "completed"
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    _switch_view(at, "records")
    # Reveal the completed-lesson history, then reopen the card.
    [c for c in at.checkbox if "completed and skipped" in (c.label or "")][0].check().run()
    reopen = [b for b in at.button if (b.key or "") == f"reopen_lesson_{lid}"]
    assert reopen, [b.key for b in at.button]
    reopen[0].click().run()
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    lesson = db.get_lesson(lid)
    acts = db.list_activities(student["id"])
    db.close()
    assert lesson["status"] == "planned"                 # back to do
    assert acts == []                                    # accidental hours cleared
    assert (lesson["metadata"] or {}).get("planned_for") == weekly.next_school_day().isoformat()


def test_reopen_right_from_the_activity_row_in_the_record(monkeypatch, tmp_path):
    """The logged-hours entry for a mistakenly-approved lesson carries its own
    '↩️ Reopen' next to Delete, so a parent fixes it where they're looking instead
    of hunting the completed-lessons list. Reported: 'i dont see where i can
    adjust a completed record?'"""
    import datetime

    st.cache_resource.clear()
    db_path = tmp_path / "reopen_row.db"
    monkeypatch.setattr(config, "DEFAULT_DB_PATH", str(db_path))
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = db.save_lesson(
        student["id"], agent="khan", subject="science", topic="t", title="Climate",
        payload={"title": "Climate"},
        metadata={"planned_for": "2026-12-12", "source": "khan"},
    )
    db.mark_student_done(lid)
    aid = db.log_activity(student_id=student["id"], title="Climate", tier="core",
                          primary_subject="science", minutes=40,
                          subject_credits={"science": 40}, occurred_on="2026-12-12",
                          source="khan", lesson_id=lid)
    db.close()

    at, _ = _open_review_tab(monkeypatch, db_path)
    _switch_view(at, "records")
    reopen = [b for b in at.button if (b.key or "") == f"reopen_act_{aid}"]
    assert reopen, [b.key for b in at.button if "reopen" in (b.key or "") or "del_act" in (b.key or "")]
    reopen[0].click().run()
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    lesson = db.get_lesson(lid)
    acts = db.list_activities(student["id"])
    db.close()
    assert lesson["status"] == "planned"                 # reopened
    assert acts == []                                    # the mistaken hours are gone
    assert (lesson["metadata"] or {}).get("planned_for") == weekly.next_school_day().isoformat()


def test_set_up_a_course_nudge_creates_the_course_in_one_click(monkeypatch, tmp_path):
    """The 'Set up a <subject> course' nudge (for a subject with no course yet)
    used to only pre-fill the hidden Add tab and rerun -- a rerun snaps tabs back,
    so nothing visibly happened. Reported: 'i click set up a reading class and
    nothing happens.' Now one click creates the course and counts its hours."""
    st.cache_resource.clear()
    db_path = tmp_path / "setup.db"
    monkeypatch.setattr(config, "DEFAULT_DB_PATH", str(db_path))
    db = Database(db_path)
    student = db.ensure_default_student()
    start, _end = db.school_year_bounds()
    # Enough untagged reading hours (no reading course yet) to surface the nudge.
    db.log_activity(student["id"], "Read-aloud", "core", "reading", 30 * 60,
                    {"reading": 30 * 60}, occurred_on=start)
    assert not db.list_courses(student["id"])  # none yet
    db.close()

    at = AppTest.from_file(HOME_PATH)
    at.session_state["parent_unlocked"] = True
    at.run(timeout=30)
    at.switch_page(str(REPO_ROOT / "pages" / "13_Course_Records.py"))
    at.run(timeout=30)

    setup = [b for b in at.button if (b.label or "").startswith("➕ Set up")]
    assert setup, [b.label for b in at.button]
    setup[0].click().run(timeout=30)
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    courses = db.list_courses(student["id"])
    assert len(courses) == 1                              # the course now exists
    assert courses[0]["credit_subject"] == "reading"
    assert db.course_minutes(courses[0]["id"]) == 30 * 60  # its hours are counted
    db.close()


def test_issuing_credit_on_an_unfinished_course_needs_an_explicit_confirm(monkeypatch, tmp_path):
    """A 1.0-credit course (≈150 hrs) with only a few hours logged looks
    unfinished, so "Issue credit" must not be a one-tap primary button -- it's
    disabled behind a confirmation tick, and only a deliberate confirm issues it.
    Reported: "the hours have not fully logged but i can seem to do it?"."""
    st.cache_resource.clear()
    db_path = tmp_path / "issue.db"
    monkeypatch.setattr(config, "DEFAULT_DB_PATH", str(db_path))
    db = Database(db_path)
    student = db.ensure_default_student()
    start, end = db.school_year_bounds()
    # Well under half the 150-hour target -> "looks unfinished". Logged before the
    # course so create_course auto-credits this matching activity to it.
    db.log_activity(student["id"], "The rock cycle", "core", "science", 5 * 60,
                    {"science": 5 * 60}, occurred_on=start)
    cid = db.create_course(student["id"], "Middle School Big History", "science",
                           start, end, credit_value=1.0)
    assert db.course_minutes(cid) == 5 * 60  # the 5 hrs are counted
    db.close()

    at = AppTest.from_file(HOME_PATH)
    at.session_state["parent_unlocked"] = True
    at.session_state[f"course_open_{cid}"] = True  # start the card expanded
    at.run(timeout=30)
    at.switch_page(str(REPO_ROOT / "pages" / "13_Course_Records.py"))
    at.run(timeout=30)
    assert not at.exception, [e.message for e in at.exception]

    # The unfinished warning shows, and the issue button is present but locked.
    assert any("looks" in (w.value or "") and "unfinished" in (w.value or "")
               for w in at.warning)
    issue = at.button(key=f"issue_{cid}")
    assert issue.disabled, "issue-credit must be locked until the parent confirms"
    # Nothing is awarded while it's locked (AppTest won't even click a disabled one).
    db = Database(db_path)
    assert not db.list_courses(student["id"])[0]["credit_awarded"]
    db.close()

    # Tick the confirmation -> the button unlocks -> clicking it issues the credit.
    at.checkbox(key=f"issue_confirm_{cid}").check().run(timeout=30)
    assert not at.button(key=f"issue_{cid}").disabled
    at.button(key=f"issue_{cid}").click().run(timeout=30)
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    course = db.list_courses(student["id"])[0]
    assert course["credit_awarded"], "a confirmed issue should award the credit"
    db.close()
