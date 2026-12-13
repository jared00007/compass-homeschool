"""Mission Control's Board and Plan-a-lesson views.

The old day-by-day "Plan next week" batch planner was removed entirely
(reported: "remove that 100%"); planning is now the per-subject
"Plan a lesson" view, which generates a whole topic as a multi-day series.
The Board view -- every subject's stories laid out on one week -- is
unchanged and covered below alongside the new Plan view.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import streamlit as st
from streamlit.testing.v1 import AppTest

from compass import config, weekly
from compass.storage.db import Database

REPO_ROOT = Path(__file__).resolve().parent.parent
HOME_PATH = str(REPO_ROOT / "Home.py")
THIS_WEEK_PATH = str(REPO_ROOT / "pages" / "14_Mission_Control.py")

# Next week's Monday -- a future week, anchored to *today* rather than a fixed
# calendar date. A hardcoded date (originally 2026-11-23) silently rots as real
# time passes it: once its week has fully elapsed, lessons planned there are
# treated as stale/backlogged and fall off the day grid, so board tests that
# expect them on a day column start failing for no code reason. Keeping it a
# future week relative to today keeps those lessons "planned ahead," never stale.
TARGET_MONDAY = weekly.week_start(date.today() + timedelta(days=14))


def _switch_mc_view(at, view_key):
    """Mission Control's Review/Board/Plan/Record/Grades surfaces are a button
    row now, not tabs, and only the active view renders. This clicks the view's
    button (idempotent -- a no-op when already on it) and returns the app."""
    current = at.session_state["mc_view"] if "mc_view" in at.session_state else None
    if current != view_key:
        [b for b in at.button if (b.key or "") == f"mc_viewbtn_{view_key}"][0].click().run()
    return at


# --- the Plan-a-lesson view: pick a subject, generate the whole series ----------


def _open_plan_view(monkeypatch, db_path):
    st.cache_resource.clear()
    monkeypatch.setattr(config, "DEFAULT_DB_PATH", db_path)
    at = AppTest.from_file(HOME_PATH)
    at.session_state["parent_unlocked"] = True
    at.run(timeout=30)
    at.switch_page(THIS_WEEK_PATH)
    at.run(timeout=30)
    assert not at.exception, [e.message for e in at.exception]
    _switch_mc_view(at, "plan")
    return at


def test_the_old_day_by_day_week_planner_is_gone(monkeypatch, tmp_path):
    """The removed batch planner: none of its widgets survive anywhere in
    Mission Control (reported: "remove that 100%")."""
    db_path = tmp_path / "plan.db"
    db = Database(db_path)
    db.ensure_default_student()
    db.close()

    at = _open_plan_view(monkeypatch, db_path)
    keys = [b.key or "" for b in at.button]
    assert not any(k.startswith("regen_week_") for k in keys)
    assert not any(k.startswith("regen_day_") for k in keys)
    assert not any(d.label.startswith("Week to plan") for d in at.date_input)


def test_plan_view_offers_a_subject_dropdown_and_defaults_to_math(monkeypatch, tmp_path):
    db_path = tmp_path / "plan.db"
    db = Database(db_path)
    db.ensure_default_student()
    db.close()

    at = _open_plan_view(monkeypatch, db_path)
    subject_select = [s for s in at.selectbox if (s.key or "") == "plan_subject_select"][0]
    assert len(subject_select.options) == 4          # one dropdown, four subjects
    assert subject_select.value == "math"            # defaults to Math
    # Math is the default panel -- its skill picker is on the page.
    assert any((s.key or "") == "math_skill" for s in at.selectbox)
    # And the one-click series generator, not a single-lesson button.
    assert any((b.key or "") == "math_gen_series" for b in at.button)


def test_switching_subject_shows_that_subjects_panel(monkeypatch, tmp_path):
    db_path = tmp_path / "plan.db"
    db = Database(db_path)
    db.ensure_default_student()
    db.close()

    at = _open_plan_view(monkeypatch, db_path)
    [s for s in at.selectbox if (s.key or "") == "plan_subject_select"][0].set_value("history").run()
    assert not at.exception, [e.message for e in at.exception]
    assert any((b.key or "") == "history_gen_series" for b in at.button)
    assert not any((s.key or "") == "math_skill" for s in at.selectbox)


def test_generating_a_series_from_mission_control(monkeypatch, tmp_path):
    """The whole point: pick a subject in Mission Control and one click writes
    the topic as an ordered, dateless series -- no day-by-day planning."""
    from unittest.mock import patch

    db_path = tmp_path / "plan.db"
    db = Database(db_path)
    s = db.ensure_default_student()
    db.close()

    at = _open_plan_view(monkeypatch, db_path)
    plan = [{"title": "Day A", "focus": "a"}, {"title": "Day B", "focus": "b"}]
    payload = {
        "title": "Generated", "activities": [{"minutes": 30}],
        "estimated_minutes": 30,
        "subject_credits": [{"subject": "math", "minutes": 30, "justification": ""}],
    }
    with patch("compass.agents.series.plan_lesson_series", return_value=plan), patch(
        "compass.agents.framework.generate_lesson", side_effect=lambda **k: dict(payload)
    ):
        [b for b in at.button if (b.key or "") == "math_gen_series"][0].click().run(timeout=60)
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    lessons = db.list_lessons(s["id"], agent="math", limit=10)
    db.close()
    assert len(lessons) == 2
    assert sorted(l["metadata"]["series_index"] for l in lessons) == [0, 1]
    assert not any("planned_for" in (l["metadata"] or {}) for l in lessons)


# --- the Board tab: every subject's stories, one week, one place ----------------


def _open_board_tab(monkeypatch, db_path):
    st.cache_resource.clear()
    monkeypatch.setattr(config, "DEFAULT_DB_PATH", db_path)
    at = AppTest.from_file(HOME_PATH)
    at.session_state["parent_unlocked"] = True
    at.run(timeout=30)
    at.switch_page(THIS_WEEK_PATH)
    at.run(timeout=30)
    assert not at.exception, [e.message for e in at.exception]
    _board_tab(at)  # switch to the board view before its widgets exist
    date_picker = [d for d in at.date_input if d.label == "Jump to any week"][0]
    date_picker.set_value(TARGET_MONDAY).run()
    assert not at.exception, [e.message for e in at.exception]
    return at, at


def _board_tab(at):
    return _switch_mc_view(at, "board")


def test_review_is_the_first_view_and_board_is_second(monkeypatch, tmp_path):
    """Mission Control opens on Review -- the parent's daily job -- with the
    planning Board right behind it in the view button row."""
    db_path = tmp_path / "week.db"
    Database(db_path).close()
    st.cache_resource.clear()
    monkeypatch.setattr(config, "DEFAULT_DB_PATH", db_path)
    at = AppTest.from_file(HOME_PATH)
    at.session_state["parent_unlocked"] = True
    at.run(timeout=30)
    at.switch_page(THIS_WEEK_PATH)
    at.run(timeout=30)
    view_labels = [b.label for b in at.button if (b.key or "").startswith("mc_viewbtn_")]
    assert view_labels[0].startswith("✅ Review")
    assert view_labels[1].startswith("📋 Board")
    # Review is the default view, so its content is what renders first.
    assert at.session_state["mc_view"] == "review"


def test_the_board_packs_each_day_from_the_top(monkeypatch, tmp_path):
    """Each day is its own column and its cards pack to the top of it, rather
    than every subject reserving an aligned row across the week. So the cards
    render in day order (Monday column first, then Tuesday, then Wednesday) --
    a lone card on a day never sits marooned at the bottom under empty slots
    for subjects other days happen to have.
    """
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    for agent, title, day_offset in [
        ("math", "Math Monday", 0),
        ("science", "Science Tuesday", 1),
        ("math", "Math Wednesday", 2),
    ]:
        day = (TARGET_MONDAY + timedelta(days=day_offset)).isoformat()
        db.save_lesson(
            student_id=student["id"], agent=agent, subject=agent, topic="t", title=title,
            payload={"title": title, "activities": []},
            metadata={"planned_for": day, "week_start": TARGET_MONDAY.isoformat()},
        )
    db.close()

    _, board_tab = _open_board_tab(monkeypatch, db_path)
    order = [e.label for e in board_tab.expander]

    def _pos(needle):
        return next(i for i, label in enumerate(order) if needle in label)

    # Rendered by day column, left to right.
    assert _pos("Math Monday") < _pos("Science Tuesday") < _pos("Math Wednesday")


def test_cards_on_one_day_sort_by_subject(monkeypatch, tmp_path):
    """Within a single day's column, cards still follow the stable subject order
    (Math above Science above English...), even when they arrived out of order,
    so a day reads consistently top-down."""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    monday = TARGET_MONDAY.isoformat()
    for agent, title in [
        ("english", "English Monday"),
        ("math", "Math Monday"),
        ("science", "Science Monday"),
    ]:
        db.save_lesson(
            student_id=student["id"], agent=agent, subject=agent, topic="t", title=title,
            payload={"title": title, "activities": []},
            metadata={"planned_for": monday, "week_start": monday},
        )
    db.close()

    _, board_tab = _open_board_tab(monkeypatch, db_path)
    order = [e.label for e in board_tab.expander]

    def _pos(needle):
        return next(i for i, label in enumerate(order) if needle in label)

    assert _pos("Math Monday") < _pos("Science Monday") < _pos("English Monday")


def test_a_prior_day_review_lesson_never_blocks_planning_a_new_one(monkeypatch, tmp_path):
    """A lesson from a prior day still awaiting his revision must not block
    planning a fresh lesson of the same subject on another day -- both live on
    their own days and both show on the board. Reported directly: "just dont
    block me moving subject into a day ... its a lesson needed to be reviewed by
    landon from prior day." (There is no longer any same-agent-same-day move
    guard at all; a genuine same-day duplicate is superseded by latest_per_day,
    the regenerate-newest-wins rule, not blocked.)"""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    monday = TARGET_MONDAY.isoformat()
    tuesday = (TARGET_MONDAY + timedelta(days=1)).isoformat()
    prior = db.save_lesson(
        student_id=student["id"], agent="english", subject="english", topic="t",
        title="Prior English", payload={"title": "Prior English", "activities": []},
        metadata={"planned_for": monday, "week_start": monday},
    )
    db.submit_lesson(prior)
    db.send_lesson_back(prior, "Redo paragraph two.")
    db.save_lesson(
        student_id=student["id"], agent="english", subject="english", topic="t",
        title="New English", payload={"title": "New English", "activities": []},
        metadata={"planned_for": tuesday, "week_start": monday},
    )
    db.close()

    _, board_tab = _open_board_tab(monkeypatch, db_path)
    labels = [e.label for e in board_tab.expander]
    assert any("Prior English" in label for label in labels)
    assert any("New English" in label for label in labels)


def test_a_planned_lesson_shows_on_the_board_with_a_move_control(monkeypatch, tmp_path):
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Locking In the Coordinate Plane",
        payload={"title": "Locking In the Coordinate Plane", "activities": []},
        metadata={
            "planned_for": TARGET_MONDAY.isoformat(),
            "week_start": TARGET_MONDAY.isoformat(),
        },
    )
    db.close()

    at, board_tab = _open_board_tab(monkeypatch, db_path)
    labels = [e.label for e in board_tab.expander]
    assert any("Locking In the Coordinate Plane" in label for label in labels)
    backlog_key = f"move_board_lesson_{lesson_id}_send_to_backlog"
    assert any(b.key == backlog_key for b in board_tab.button)

    # "Deeper review": a lesson's real full-content view can't be a
    # st.page_link -- Activity Log's own review tab isn't its first tab,
    # and a page_link can only ever open a page on its first one. A
    # same-page st.dialog sidesteps that entirely; opening it here must
    # show the lesson's actual content, not just a link that goes nowhere
    # useful.
    view_key = f"board_view_lesson_{lesson_id}"
    assert any(b.key == view_key for b in board_tab.button)
    at.button(key=view_key).click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert any("Locking In the Coordinate Plane" in s.value for s in at.subheader)


def test_a_parent_can_mark_an_overdue_lesson_done_from_the_board(monkeypatch, tmp_path):
    """A lesson he finished off-app (or whose turn-in stuck) sits 'overdue' with
    no path to done -- the review queue only completes a lesson he TURNED IN.
    The board's '✅ Mark done' logs the hours and completes it. Reported: 'this
    card on his board, i cant seem to mark as done ... he did it but it still
    says overdue.'"""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="When the Line Doesn't Start at Zero",
        payload={"title": "When the Line Doesn't Start at Zero", "overview": "y=mx+b",
                 "estimated_minutes": 45, "activities": [],
                 "subject_credits": [{"subject": "math", "minutes": 45}]},
        # A planned (never-turned-in) lesson on the board -- the overdue case is the
        # same lesson on a past day; Mark done isn't gated on overdue, just on
        # not-yet-done, so planning it on the board week is enough to exercise it.
        metadata={"planned_for": TARGET_MONDAY.isoformat(),
                  "week_start": TARGET_MONDAY.isoformat()},
    )
    db.close()

    at, board_tab = _open_board_tab(monkeypatch, db_path)
    done_key = f"board_markdone_{lesson_id}"
    assert any(b.key == done_key for b in board_tab.button), "expected a Mark done button"
    at.button(key=done_key).click().run()
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    lesson = [l for l in db.list_lessons(student["id"]) if l["id"] == lesson_id][0]
    activities = db.list_activities(student["id"])
    db.close()
    assert lesson["status"] == "completed"          # no longer overdue
    assert len(activities) == 1                      # and the time is counted
    assert activities[0]["minutes"] == 45 and activities[0]["source"] == "math"
    # ...and the "did the work today" signal is stamped, so the card shows the
    # green check and it rolls into the "done today" count (reported: it didn't).
    assert (lesson["metadata"] or {}).get("student_done_on") == date.today().isoformat()


def test_a_submitted_khan_card_can_still_be_rescheduled(monkeypatch, tmp_path):
    """Reported: a Khan card he'd moved to today had no 📅 move control to bump
    it to tomorrow, because he'd already tapped turn-in -- status 'submitted' --
    and the control was gated to planned/needs_revision only. A parent must be
    able to reschedule any card he hasn't *finished*, including one he's turned
    in but you haven't reviewed yet."""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="khan", subject="math", topic="Linear equations",
        title="Khan Academy: Graphing proportional relationships",
        payload={"title": "Graphing proportional relationships", "activities": []},
        metadata={
            "planned_for": TARGET_MONDAY.isoformat(),
            "week_start": TARGET_MONDAY.isoformat(),
            "source": "khan", "khan_unit": "Linear equations", "khan_unit_number": 1,
        },
    )
    db.submit_lesson(lesson_id)  # he's turned it in -> status 'submitted'
    db.close()

    _, board_tab = _open_board_tab(monkeypatch, db_path)
    backlog_key = f"move_board_lesson_{lesson_id}_send_to_backlog"
    assert any(b.key == backlog_key for b in board_tab.button), (
        "a submitted Khan card should still offer the parent move control"
    )


def test_the_board_day_header_shows_a_per_day_time_total(monkeypatch, tmp_path):
    """A parent asked to see "the total time for each and quick sum of total
    for the day... to ensure balance and not too heavy or too light days." Two
    lessons on Monday summing to 2h must show ≈2h under Monday's date, so a
    heavy day reads at a glance."""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    for agent, title, minutes in (("math", "Fractions", 75), ("science", "Volcanoes", 45)):
        db.save_lesson(
            student_id=student["id"], agent=agent, subject=agent, topic="t",
            title=title,
            payload={"title": title, "activities": [], "estimated_minutes": minutes},
            metadata={
                "planned_for": TARGET_MONDAY.isoformat(),
                "week_start": TARGET_MONDAY.isoformat(),
            },
        )
    db.close()

    at, _ = _open_board_tab(monkeypatch, db_path)
    captions = " ".join(c.value for c in at.caption)
    assert "≈2h" in captions, "Monday's header should sum its two lessons to ≈2h"


def test_the_parent_board_offers_an_editable_time_estimate(monkeypatch, tmp_path):
    """A parent asked to edit each block's estimate "just like point scorng in
    sprints." The parent board must offer a number input pre-filled with the
    card's current estimate; saving it feeds the day total."""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    skill_id = db.add_life_skill(student["id"], "Do the laundry", description="d")
    db.set_life_skill_active(skill_id, True)
    db.schedule_life_skill(skill_id, TARGET_MONDAY.isoformat())
    db.close()

    at, board_tab = _open_board_tab(monkeypatch, db_path)
    estimate_inputs = [n for n in at.number_input if n.key == f"board_est_life_skill_{skill_id}"]
    assert estimate_inputs, "the parent board should offer an editable estimate for the card"
    # Pre-filled with the life-skill block default (30), not blank.
    assert estimate_inputs[0].value == 30


def test_a_saved_estimate_override_feeds_the_day_total(monkeypatch, tmp_path):
    """The point of editing the estimate: a parent's saved number, not the
    default, is what the day header sums. A single life skill on Monday with a
    90-minute override must make Monday read ≈1h 30m, not the 30m default."""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    skill_id = db.add_life_skill(student["id"], "Do the laundry", description="d")
    db.set_life_skill_active(skill_id, True)
    db.schedule_life_skill(skill_id, TARGET_MONDAY.isoformat())
    db.set_board_estimate("life_skill", skill_id, 90)  # the parent's own estimate
    db.close()

    at, _ = _open_board_tab(monkeypatch, db_path)
    captions = " ".join(c.value for c in at.caption)
    assert "≈1h 30m" in captions
    # And the card's own tag shows the override, not the 30m default.
    inputs = [n for n in at.number_input if n.key == f"board_est_life_skill_{skill_id}"]
    assert inputs and inputs[0].value == 90


def test_the_parent_board_full_lesson_still_shows_the_answer_key(monkeypatch, tmp_path):
    """The flip side of the student redaction: on the *parent's* This Week
    board (parent_unlocked), the "View full lesson" dialog is a planning tool,
    so it must still show the quiz answer key and offer the whole-lesson PDF --
    the same content the parent gets everywhere else."""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Fractions Face-Off",
        payload={
            "title": "Fractions Face-Off",
            "activities": [],
            "quiz": [
                {
                    "question": "What is 1/2 + 1/4?",
                    "choices": ["3/4", "2/6", "1/6"],
                    "correct_index": 0,
                }
            ],
        },
        metadata={
            "planned_for": TARGET_MONDAY.isoformat(),
            "week_start": TARGET_MONDAY.isoformat(),
        },
    )
    db.close()

    at, _ = _open_board_tab(monkeypatch, db_path)
    at.button(key=f"board_view_lesson_{lesson_id}").click().run()
    assert not at.exception, [e.message for e in at.exception]
    expander_labels = " ".join(e.label for e in at.expander)
    assert "Quiz answer key" in expander_labels
    pdf_keys = [d.key for d in at.get("download_button")]
    assert f"board_pdf_{lesson_id}" in pdf_keys


def test_parent_can_attach_a_resource_to_an_upcoming_board_lesson(monkeypatch, tmp_path):
    """Prepping the night before: from the parent board's "View full lesson"
    dialog, a parent can bundle a resource into a lesson he hasn't turned in yet
    (reported: the review-page editor only reaches already-submitted lessons)."""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="science", subject="science", topic="t",
        title="Volcanoes",
        payload={"title": "Volcanoes", "activities": []},
        metadata={
            "planned_for": TARGET_MONDAY.isoformat(),
            "week_start": TARGET_MONDAY.isoformat(),
        },
    )
    db.close()

    at, _ = _open_board_tab(monkeypatch, db_path)
    at.button(key=f"board_view_lesson_{lesson_id}").click().run()
    assert not at.exception, [e.message for e in at.exception]
    # The parent-side resource editor is wired into the preview dialog: its
    # add-a-resource inputs and button are present for this exact lesson. (The
    # add -> db.add_lesson_resource path itself is covered in test_lesson_resources;
    # an st.dialog can't be driven across the reruns a full add would take here.)
    input_keys = [t.key or "" for t in at.text_input]
    button_keys = [b.key or "" for b in at.button]
    assert f"addres_label_{lesson_id}" in input_keys
    assert f"addres_url_{lesson_id}" in input_keys
    assert f"addres_btn_{lesson_id}" in button_keys


def test_moving_a_story_to_a_different_week_shows_a_notice_not_just_a_vanish(
    monkeypatch, tmp_path
):
    """A parent moving a backlogged lesson onto a date that lands in a
    *different* week (reported directly: "i moved two math lessons from
    backlog to their own dates... and they have disappeared") must never
    just vanish from the board with no explanation -- board_for_week only
    ever returns the one week it's asked for, so the card leaving the
    currently-viewed week is correct, but it needs to say so. This can't
    be `st.toast` -- confirmed against this app's actual Streamlit version
    that a toast fired in the same run as the move control's own
    `st.rerun()` never reaches the browser at all -- so the notice has to
    survive via session_state and render as a real `st.info` instead.
    """
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Locking In the Coordinate Plane",
        payload={"title": "Locking In the Coordinate Plane", "activities": []},
        metadata={
            "planned_for": TARGET_MONDAY.isoformat(),
            "week_start": TARGET_MONDAY.isoformat(),
            "held_back": True,
        },
    )
    db.close()

    at, board_tab = _open_board_tab(monkeypatch, db_path)
    date_key = f"move_board_lesson_{lesson_id}_date_{TARGET_MONDAY.isoformat()}"
    date_widget = [d for d in board_tab.date_input if d.key == date_key][0]
    next_week_date = TARGET_MONDAY + timedelta(days=8)  # a Tuesday, the week after
    date_widget.set_value(next_week_date).run()
    # The move commits on the explicit button, not on the date change alone.
    [
        b for b in _board_tab(at).button
        if b.key == f"move_board_lesson_{lesson_id}_assign_btn"
    ][0].click().run()
    assert not at.exception, [e.message for e in at.exception]

    board_tab = _board_tab(at)
    infos = [i.value for i in board_tab.info]
    assert any(
        next_week_date.isoformat() in text and "next week's board" in text for text in infos
    ), infos
    # And the notice is one-shot -- it must not still be there after another run.
    at.run(timeout=30)
    board_tab = _board_tab(at)
    assert not board_tab.info


def test_a_life_skill_shows_on_the_board_with_a_move_control(monkeypatch, tmp_path):
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    db.seed_life_skills(student["id"])
    skill = db.list_life_skills(student["id"])[0]
    db.schedule_life_skill(skill["id"], TARGET_MONDAY.isoformat())
    db.close()

    _, board_tab = _open_board_tab(monkeypatch, db_path)
    labels = [e.label for e in board_tab.expander]
    assert any(skill["title"] in label for label in labels)
    backlog_key = f"move_board_ls_{skill['id']}_send_to_backlog"
    assert any(b.key == backlog_key for b in board_tab.button)
    captions = " ".join(c.value for c in board_tab.caption)
    assert 'Under the "Checklist" tab.' in captions


def test_a_backlogged_story_shows_in_its_epics_backlog_panel_section(monkeypatch, tmp_path):
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    db.seed_life_skills(student["id"])
    skill = db.list_life_skills(student["id"])[0]
    db.schedule_life_skill(skill["id"], TARGET_MONDAY.isoformat())
    db.set_life_skill_active(skill["id"], False)
    db.close()

    _, board_tab = _open_board_tab(monkeypatch, db_path)
    markdowns = " ".join(m.value for m in board_tab.markdown)
    assert "📋 Product Backlog" in markdowns
    life_skills_expanders = [
        e for e in board_tab.expander if e.label.startswith("🛠️ Life Skills")
    ]
    assert life_skills_expanders, "the Life Skills epic section must be offered"
    card_labels = [e.label for e in life_skills_expanders[0].expander]
    assert any(skill["title"] in label for label in card_labels)


def test_moving_a_life_skill_from_the_board_reschedules_it(monkeypatch, tmp_path):
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    db.seed_life_skills(student["id"])
    skill = db.list_life_skills(student["id"])[0]
    db.schedule_life_skill(skill["id"], TARGET_MONDAY.isoformat())
    db.close()

    _, board_tab = _open_board_tab(monkeypatch, db_path)
    send_key = f"move_board_ls_{skill['id']}_send_to_backlog"
    board_tab.button(key=send_key).click().run()

    db = Database(db_path)
    reloaded = next(s for s in db.list_life_skills(student["id"]) if s["id"] == skill["id"])
    db.close()
    assert reloaded["active"] == 0


def test_reactivating_a_lesson_from_the_board_does_not_clobber_its_picked_day(
    monkeypatch, tmp_path
):
    """The actual bug behind "i moved two math lessons from backlog to
    their own dates, 9/2 and 9/3, and they have disappeared": reactivating
    a backlogged lesson used to call reschedule_lesson(lid, date.today())
    -- clobbering whatever day a parent had already picked for it back to
    today. Exercised end to end here: pick a real day, send it back to
    the backlog, then take it back out via the "Take out of Backlog"
    button -- the day picked in step one must survive all of it.
    """
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="history", subject="history", topic="t",
        title="1776: The Year the Colonies Broke Up With a King",
        payload={"title": "1776: The Year the Colonies Broke Up With a King", "activities": []},
        metadata={
            "planned_for": TARGET_MONDAY.isoformat(),
            "week_start": TARGET_MONDAY.isoformat(),
            "held_back": True,
        },
    )
    db.close()

    picked_day = TARGET_MONDAY + timedelta(days=1)  # a Tuesday, same week

    at, board_tab = _open_board_tab(monkeypatch, db_path)
    date_key = f"move_board_lesson_{lesson_id}_date_{TARGET_MONDAY.isoformat()}"
    date_widget = [d for d in board_tab.date_input if d.key == date_key][0]
    date_widget.set_value(picked_day).run()
    [
        b for b in _board_tab(at).button
        if b.key == f"move_board_lesson_{lesson_id}_assign_btn"
    ][0].click().run()
    assert not at.exception, [e.message for e in at.exception]

    # Send it back to the backlog, then take it out again with the
    # dedicated button -- the exact two-step sequence the old bidirectional
    # checkbox's un-check path used to get wrong.
    board_tab = _board_tab(at)
    board_tab.button(key=f"move_board_lesson_{lesson_id}_send_to_backlog").click().run()
    assert not at.exception, [e.message for e in at.exception]

    board_tab = _board_tab(at)
    board_tab.button(key=f"move_board_lesson_{lesson_id}_take_out_of_backlog").click().run()
    assert not at.exception, [e.message for e in at.exception]

    db = Database(db_path)
    reloaded = db.get_lesson(lesson_id)
    db.close()
    assert reloaded["metadata"]["planned_for"] == picked_day.isoformat()
    assert "held_back" not in reloaded["metadata"]


def test_the_calendar_picker_jumps_the_board_to_any_week(monkeypatch, tmp_path):
    """Jumping straight to a week is the date picker's job (the old This
    week/Next week buttons were duplicative of it): set it to a Monday and
    that week's lessons show."""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    next_monday = weekly.default_plan_target()
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Next Week's Lesson",
        payload={"title": "Next Week's Lesson", "activities": []},
        metadata={"planned_for": next_monday.isoformat(), "week_start": next_monday.isoformat()},
    )
    db.close()

    at, board_tab = _open_board_tab(monkeypatch, db_path)
    # Parked on TARGET_MONDAY -- next week's lesson isn't visible yet.
    assert not any("Next Week's Lesson" in e.label for e in board_tab.expander)

    date_widget = [d for d in board_tab.date_input if d.key == "board_week_picker"][0]
    date_widget.set_value(next_monday).run()

    board_tab = _board_tab(at)
    assert any("Next Week's Lesson" in e.label for e in board_tab.expander)
    assert lesson_id  # sanity: the lesson really was created


def test_the_board_arrows_step_the_viewed_week_one_at_a_time(monkeypatch, tmp_path):
    """One button per direction pages the board a week at a time (the calendar
    picker handles jumping straight to any week)."""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    db.ensure_default_student()
    db.close()

    at, board_tab = _open_board_tab(monkeypatch, db_path)  # parked on TARGET_MONDAY
    # Two steps forward = two weeks past the currently-viewed Monday.
    for _ in range(2):
        board_tab = _board_tab(at)
        [b for b in board_tab.button if b.label == "Next week ▶"][0].click().run()
    board_tab = _board_tab(at)
    date_widget = [d for d in board_tab.date_input if d.key == "board_week_picker"][0]
    assert weekly.week_start(date_widget.value) == TARGET_MONDAY + timedelta(days=14)

    # One step back = one week earlier.
    [b for b in board_tab.button if b.label == "◀ Prev week"][0].click().run()
    board_tab = _board_tab(at)
    date_widget = [d for d in board_tab.date_input if d.key == "board_week_picker"][0]
    assert weekly.week_start(date_widget.value) == TARGET_MONDAY + timedelta(days=7)


def test_view_full_lesson_works_for_a_story_on_next_weeks_board(monkeypatch, tmp_path):
    """Reported directly: "the navigation for next weeks board, go to full
    lesson, doesnt actually work." It couldn't have -- a st.page_link only
    ever opens a page on its *first* tab, and Activity Log's "To review"
    tab is its third, so the link landed on an unrelated empty screen no
    matter which week the lesson was on. The dialog-based replacement
    needs no tab at all, so it has to work identically here as it does
    for a lesson on the currently-displayed week.
    """
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    next_monday = weekly.default_plan_target()
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="math", subject="math", topic="t",
        title="Next Week's Full Lesson Content",
        payload={
            "title": "Next Week's Full Lesson Content",
            "overview": "A lesson genuinely worth reading in full.",
            "activities": [],
        },
        metadata={"planned_for": next_monday.isoformat(), "week_start": next_monday.isoformat()},
    )
    db.close()

    at, board_tab = _open_board_tab(monkeypatch, db_path)
    date_widget = [d for d in board_tab.date_input if d.key == "board_week_picker"][0]
    date_widget.set_value(next_monday).run()

    board_tab = _board_tab(at)
    view_key = f"board_view_lesson_{lesson_id}"
    assert any(
        b.key == view_key for b in board_tab.button
    ), "the View full lesson button must be offered for a lesson on next week's board"
    at.button(key=view_key).click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert any(
        "A lesson genuinely worth reading in full." in m.value for m in at.markdown
    ), "the dialog must show the lesson's actual content, not just navigate away"


# --- Product Backlog panel: every parked story, any week it came from ----------


def test_the_backlog_panel_includes_a_story_parked_from_a_totally_different_week(
    monkeypatch, tmp_path
):
    """The actual ask this panel exists to satisfy: 'backlog should include
    all stories I put into the backlog' -- not just ones parked from the
    week currently being viewed."""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lesson_id = db.save_lesson(
        student_id=student["id"], agent="history", subject="history", topic="t",
        title="Origins of the Cold War",
        payload={"title": "Origins of the Cold War", "activities": []},
        metadata={
            "planned_for": (TARGET_MONDAY - timedelta(days=90)).isoformat(),
            "week_start": (TARGET_MONDAY - timedelta(days=90)).isoformat(),
        },
    )
    db.send_to_backlog(lesson_id)
    db.close()

    _, board_tab = _open_board_tab(monkeypatch, db_path)
    history_expanders = [e for e in board_tab.expander if e.label.startswith("🏛️ History")]
    assert history_expanders, "a story parked months ago must still surface in its epic's panel section"
    card_labels = [e.label for e in history_expanders[0].expander]
    assert any("Origins of the Cold War" in label for label in card_labels)


def test_the_backlog_search_filters_cards_by_name_unit_or_course(monkeypatch, tmp_path):
    """Reported: pairing a skill seen in Khan to a card made weeks ago meant
    scrolling every unit. A search box filters the parked backlog -- the Khan
    epic header count reflects the matches, and a no-hit search says so."""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    sid = db.ensure_default_student()["id"]
    for title, unit in [
        ("Khan Academy: Exponents review", "Exponents"),
        ("Khan Academy: Multiplying decimals", "Decimals"),
        ("Khan Academy: Linear equations", "Equations"),
    ]:
        lid = db.save_lesson(
            student_id=sid, agent="khan", subject="math", topic=unit, title=title,
            payload={"title": title, "activities": []},
            metadata={"source": "khan", "khan_course_id": "c1",
                      "khan_course": "Pre-algebra", "khan_unit": unit},
        )
        db.send_to_backlog(lid)
    db.close()

    at, board_tab = _open_board_tab(monkeypatch, db_path)
    search = [t for t in at.text_input if (t.key or "") == "board_backlog_search"]
    assert search, "the parent backlog must offer a search box"

    # A term that matches one card narrows the Khan epic to a single result.
    search[0].set_value("decimals").run()
    assert not at.exception, [e.message for e in at.exception]
    md_all = " ".join(m.value for m in _board_tab(at).markdown)
    assert "Khan Academy (1)" in md_all

    # A term that matches nothing says so plainly.
    [t for t in at.text_input if (t.key or "") == "board_backlog_search"][0].set_value(
        "zzznomatch"
    ).run()
    assert not at.exception, [e.message for e in at.exception]
    infos = " ".join(i.value for i in _board_tab(at).info)
    assert "No parked cards match" in infos


def test_the_board_columns_are_monday_through_friday_only_no_sixth_backlog_column(
    monkeypatch, tmp_path
):
    """Backlog moved into its own panel -- the day side of the board no
    longer carries a sixth column for it."""
    db_path = tmp_path / "week.db"
    Database(db_path).close()

    _, board_tab = _open_board_tab(monkeypatch, db_path)
    # Day headers are now colored HTML pills (see _WEEKDAY_COLORS), not
    # plain "**Mon**"-style markdown -- check for the day abbreviation
    # inside whichever markdown block renders it instead.
    day_markdowns = " ".join(m.value for m in board_tab.markdown)
    for day in ("Mon", "Tue", "Wed", "Thu", "Fri"):
        assert f">{day}</span>" in day_markdowns
    # The old day-column-style "**🗄️ Backlog**" header is gone -- it's now
    # the panel's own "📋 Product Backlog" heading instead.
    assert not any(m.value == "**🗄️ Backlog**" for m in board_tab.markdown)
    assert any(m.value == "**📋 Product Backlog**" for m in board_tab.markdown)


def test_backlog_bulk_scheduler_moves_selected_cards_in_one_click(monkeypatch, tmp_path):
    """The multi-select backlog mover: tick several parked cards, pick one day,
    and a single click reschedules them all (and clears held_back) -- the fix for
    the clunky per-card 'open popover, pick a day, confirm' flow. Only the ticked
    cards move; the rest stay parked."""
    from compass.ui import board

    db = Database(tmp_path / "bulk.db")
    student = db.ensure_default_student()
    sid = student["id"]
    ids = []
    for i in range(3):
        lid = db.save_lesson(
            student_id=sid, agent="khan", subject="math", topic="U1",
            title=f"Khan Academy: Skill {i}",
            payload={"title": f"Skill {i}", "activities": []},
            metadata={"source": "khan", "khan_course_id": "c1", "khan_unit": "U1"},
        )
        db.send_to_backlog(lid)
        ids.append(lid)
    cards = [("lesson", db.get_lesson(l)) for l in ids]
    week_start = weekly.week_start(date.today())
    # The move targets are this week's weekdays; tick two cards and "click" Monday.
    monday = weekly.week_dates(week_start, include_friday=True)[0]
    target = monday.isoformat()
    target_label = monday.strftime("%a %-d")

    class _Stop(Exception):
        pass

    class _Ctx:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    class _Col:
        def form_submit_button(self, label=None, *a, **k):
            return label == target_label
        def date_input(self, *a, **k):
            return date.fromisoformat(target)
        def __getattr__(self, _n):
            return lambda *a, **k: None

    class _FakeSt:
        def __init__(self, picks):
            self.session_state = dict(picks)
        def form(self, *a, **k):
            return _Ctx()
        def columns(self, spec, *a, **k):
            n = spec if isinstance(spec, int) else len(spec)
            return [_Col() for _ in range(n)]
        def checkbox(self, *a, **k):
            return bool(self.session_state.get(k.get("key")))
        def form_submit_button(self, label=None, *a, **k):
            return label == target_label
        def date_input(self, *a, **k):
            return date.fromisoformat(target)
        def rerun(self):
            raise _Stop()
        def __getattr__(self, _n):
            return lambda *a, **k: None

    # Tick the first two of the three parked cards (select-all left off).
    picks = {f"bulkkey_pick_{ids[0]}": True, f"bulkkey_pick_{ids[1]}": True}
    monkeypatch.setattr(board._ui, "st", _FakeSt(picks))
    try:
        board._render_unit_bulk_scheduler(
            db, student, cards, key="bulkkey", board_week_start=week_start,
        )
    except _Stop:
        pass

    for lid in ids[:2]:
        meta = db.get_lesson(lid)["metadata"]
        assert meta.get("planned_for") == target, "ticked card should move to the clicked day"
        assert "held_back" not in meta, "moving a card takes it out of the backlog"
    assert db.get_lesson(ids[2])["metadata"].get("held_back") is True, "unticked card stays parked"
    db.close()


def test_the_backlog_bulk_mover_renders_when_a_unit_is_open(monkeypatch, tmp_path):
    """End-to-end: a parked Khan card, course + unit toggles opened, renders the
    bulk-move form -- a select-all checkbox and a per-card checkbox -- with no
    exception. The whole thing is one st.form, so ticking a card doesn't rerun
    (no glitchy view restart); only clicking a day submits and moves."""
    db_path = tmp_path / "week.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    lid = db.save_lesson(
        student_id=student["id"], agent="khan", subject="math", topic="U1",
        title="Khan Academy: Graphing proportional relationships",
        payload={"title": "Graphing proportional relationships", "activities": []},
        metadata={"source": "khan", "khan_course_id": "c1", "khan_unit": "U1"},
    )
    db.send_to_backlog(lid)
    db.close()

    at, _ = _open_board_tab(monkeypatch, db_path)
    # Open the course and unit folds (manual toggles backed by session_state).
    at.session_state["board_khan_course_open_0"] = True
    at.session_state["board_khan_unit_open_0_0"] = True
    at.run(timeout=30)
    assert not at.exception, [e.message for e in at.exception]
    cb_keys = {c.key or "" for c in at.checkbox}
    assert "board_bulk_0_0_selall" in cb_keys, "a select-all checkbox should render"
    assert f"board_bulk_0_0_pick_{lid}" in cb_keys, "each parked card should render a checkbox"
