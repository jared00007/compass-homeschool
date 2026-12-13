"""Weekly planning -- Friday reviews the week just finished and plans the
week ahead.

Two things worth pinning down here: the date math (which Monday does a given
day belong to, what "next week" means), and the orchestration split between
Science/English/History (four independent, fresh topics -- each day's own
state update is what makes the next call different) and Math (one skill for
the whole week, since the mastery gate means nothing changes between calls
made in the same sitting without a real graded assessment in between).
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from compass.storage.db import Database
from compass.weekly import (
    EPIC_ORDER,
    board_for_week,
    default_plan_target,
    due_lessons,
    epic_for,
    group_backlog_by_epic,
    is_backlogged,
    latest_per_day,
    next_school_day,
    today_subject_status,
    week_dates,
    week_start,
)

STUDENT = {"id": 1, "name": "Landon", "grade": "8"}


# --- date helpers ----------------------------------------------------------------


@pytest.mark.parametrize(
    "on,expected_monday",
    [
        (date(2026, 8, 10), date(2026, 8, 10)),  # a Monday
        (date(2026, 8, 14), date(2026, 8, 10)),  # a Friday, same week
        (date(2026, 8, 16), date(2026, 8, 10)),  # a Sunday, still that week
        (date(2026, 8, 17), date(2026, 8, 17)),  # the following Monday
    ],
)
def test_week_start_finds_the_monday(on, expected_monday):
    assert week_start(on) == expected_monday


def test_week_start_defaults_to_today():
    assert week_start() == week_start(date.today())


@pytest.mark.parametrize(
    "on,expected",
    [
        (date(2026, 12, 14), date(2026, 12, 14)),  # Monday -> itself
        (date(2026, 12, 18), date(2026, 12, 18)),  # Friday -> itself
        (date(2026, 12, 12), date(2026, 12, 14)),  # Saturday -> Monday
        (date(2026, 12, 13), date(2026, 12, 14)),  # Sunday -> Monday
    ],
)
def test_next_school_day_skips_the_weekend(on, expected):
    assert next_school_day(on) == expected


def test_a_weekend_scheduled_lesson_still_shows_in_the_backlog(tmp_path):
    """A lesson scheduled for a Saturday/Sunday has no Mon-Fri column to land on,
    so it must surface in the backlog on EVERY week's board -- otherwise it's
    invisible on any week but its own and reads as lost. Reported: reopened cards
    'missing ... they arent in the backlog either' after landing on a weekend."""
    db = Database(tmp_path / "wk.db")
    student = db.ensure_default_student()
    lid = db.save_lesson(
        student["id"], agent="khan", subject="science", topic="t", title="U7 2. Space",
        payload={"title": "U7 2. Space"},
        metadata={"planned_for": "2026-12-12", "week_start": "2026-12-07", "source": "khan"},
    )

    def in_backlog(board):
        return any(i.get("id") == lid for _k, i in board["backlog"])

    # Its own week, and a completely different week -- found in the backlog both ways.
    own = board_for_week(db, student, date(2026, 12, 7), today=date(2026, 12, 12))
    other = board_for_week(db, student, date(2026, 11, 30), today=date(2026, 12, 12))
    assert in_backlog(own)
    assert in_backlog(other)
    # ...and listed once, not duplicated, on its own week.
    assert sum(1 for _k, i in own["backlog"] if i.get("id") == lid) == 1
    db.close()


def test_week_dates_is_monday_through_thursday_only():
    dates = week_dates(date(2026, 8, 10))
    assert dates == [date(2026, 8, 10), date(2026, 8, 11), date(2026, 8, 12), date(2026, 8, 13)]


def test_week_dates_can_include_friday_as_a_fifth_option():
    """Friday stays out unless explicitly asked for -- the escape hatch for
    a week where a holiday on another weekday means Friday's needed as a
    substitute lesson day instead."""
    dates = week_dates(date(2026, 8, 10), include_friday=True)
    assert dates == [
        date(2026, 8, 10),
        date(2026, 8, 11),
        date(2026, 8, 12),
        date(2026, 8, 13),
        date(2026, 8, 14),
    ]


def test_default_plan_target_is_the_monday_after_next():
    """Planning always targets the week ahead, not the one about to end --
    Friday Aug 14 sits in the week starting Aug 10, so the plan target is
    Aug 17, not Aug 10 itself."""
    assert default_plan_target(date(2026, 8, 14)) == date(2026, 8, 17)


# --- latest_per_day: one board card per deliberately-assigned lesson --------------


def _lesson(id, agent, planned_for):
    return {"id": id, "agent": agent, "metadata": {"planned_for": planned_for}}


def test_latest_per_day_keeps_two_same_subject_lessons_on_one_day():
    """A parent can assign two Compass lessons of the same subject to one day on
    purpose; both must show. `planned_for` is only ever set by an explicit
    reschedule, so two dated math rows on a day are always two real lessons, not
    a regenerated duplicate. Reported: "i assigned landon two math lessons, both
    compass... it only displays one in the board view on that day."""
    lessons = [
        _lesson(1, "math", "2026-08-10"),
        _lesson(2, "math", "2026-08-10"),
    ]
    result = latest_per_day(lessons)
    assert {l["id"] for l in result} == {1, 2}


def test_latest_per_day_keeps_different_agents_and_days_separate():
    lessons = [
        _lesson(1, "math", "2026-08-10"),
        _lesson(2, "science", "2026-08-10"),
        _lesson(3, "math", "2026-08-11"),
    ]
    result = latest_per_day(lessons)
    assert {(l["id"]) for l in result} == {1, 2, 3}


def test_latest_per_day_sorts_by_planned_for_then_id():
    lessons = [
        _lesson(5, "math", "2026-08-12"),
        _lesson(1, "science", "2026-08-10"),
        _lesson(3, "english", "2026-08-10"),
    ]
    result = latest_per_day(lessons)
    assert [l["id"] for l in result] == [1, 3, 5]


def test_latest_per_day_never_collapses_multiple_khan_cards_on_one_day():
    """Regression: Khan cards all share the `khan` agent, and a parent assigns
    several to the same day on purpose -- keying them by (agent, day) like
    regenerated lessons made all but one vanish (reported: "moved two Khan math
    lessons to today and only one shows"). Each is kept by its own id."""
    lessons = [
        _lesson(1, "khan", "2026-08-10"),
        _lesson(2, "khan", "2026-08-10"),
        _lesson(3, "khan", "2026-08-10"),
    ]
    result = latest_per_day(lessons)
    assert {l["id"] for l in result} == {1, 2, 3}


# --- due_lessons: "what's actually due now," not "whatever was generated most recently" ---


def test_due_lessons_picks_todays_over_a_later_generated_id():
    """The regression this exists to fix: batch-planning a whole week in one
    sitting means Friday's lesson has the highest id even though today is
    Tuesday -- id order must not win over the actual planned day."""
    lessons = [
        _lesson(5, "math", "2026-08-14"),  # Friday, generated last -> highest id
        _lesson(2, "math", "2026-08-11"),  # Tuesday -- today
    ]
    result = due_lessons(lessons, "2026-08-11")
    assert [l["id"] for l in result] == [2]


def test_due_lessons_excludes_anything_planned_for_a_later_day():
    lessons = [_lesson(1, "math", "2026-08-12")]  # Wednesday
    assert due_lessons(lessons, "2026-08-11") == []  # today is Tuesday


def test_due_lessons_includes_an_overdue_lesson_from_an_earlier_day():
    lessons = [_lesson(1, "math", "2026-08-10")]  # Monday, never done
    assert due_lessons(lessons, "2026-08-11") == lessons  # today is Tuesday


def test_due_lessons_sorts_oldest_overdue_first():
    lessons = [
        _lesson(1, "math", "2026-08-11"),  # today
        _lesson(2, "math", "2026-08-10"),  # overdue from yesterday
    ]
    result = due_lessons(lessons, "2026-08-11")
    assert [l["id"] for l in result] == [2, 1]


def test_due_lessons_puts_untagged_lessons_last():
    """A lesson generated the ordinary on-demand way (no day attached at
    all) is still due now -- it just yields to anything with a real day."""
    untagged = {"id": 9, "agent": "math", "metadata": {}}
    lessons = [untagged, _lesson(1, "math", "2026-08-11")]
    result = due_lessons(lessons, "2026-08-11")
    assert [l["id"] for l in result] == [1, 9]


def test_due_lessons_on_an_all_untagged_list_preserves_input_order():
    """No day tags anywhere (a family that's never used weekly batch
    planning) -- behaves like the old "most recent first" selection, since
    the caller already sorts lessons that way before calling this."""
    lessons = [
        {"id": 2, "agent": "math", "metadata": {}},
        {"id": 1, "agent": "math", "metadata": {}},
    ]
    result = due_lessons(lessons, "2026-08-11")
    assert [l["id"] for l in result] == [2, 1]


def test_due_lessons_excludes_a_lesson_from_a_fully_elapsed_week():
    """The Backlog feature's actual effect on due_lessons: merely overdue
    (same week) still surfaces, same as always, but once the whole week's
    gone by it's backlogged instead -- pulled out of the due list entirely,
    not just sorted to the bottom of it."""
    lessons = [_lesson(1, "math", "2026-08-10")]  # Monday, week of Aug 10
    assert due_lessons(lessons, "2026-08-18") == []  # the following Tuesday


# --- is_backlogged: a whole week's gone by without it being turned in -----------


def test_is_backlogged_false_for_a_lesson_still_within_its_own_week():
    lesson = _lesson(1, "math", "2026-08-10")  # Monday
    assert not is_backlogged(lesson, "2026-08-13")  # Thursday, same week


def test_is_backlogged_true_once_its_own_week_has_fully_ended():
    lesson = _lesson(1, "math", "2026-08-10")  # Monday, week of Aug 10
    assert is_backlogged(lesson, "2026-08-18")  # Tuesday, the following week


def test_is_backlogged_false_for_an_untagged_on_demand_lesson():
    """No planned_for at all -- no week concept, so it's never backlogged,
    matching due_lessons' own unbounded treatment of one."""
    untagged = {"id": 9, "agent": "math", "metadata": {}}
    assert not is_backlogged(untagged, "2026-08-18")


def test_is_backlogged_true_when_held_back_even_within_this_week():
    """A parent's own "not this week" call, any day -- the manual
    counterpart to a whole week quietly running out on its own. Still
    true even when the lesson isn't due yet, let alone overdue."""
    lesson = {"id": 1, "agent": "math", "metadata": {"planned_for": "2026-08-14", "held_back": True}}
    assert is_backlogged(lesson, "2026-08-10")  # planned_for is still 4 days out


def test_is_backlogged_true_when_held_back_with_no_planned_for_at_all():
    """Even an on-demand lesson (no week concept) can be sent to backlog
    by hand -- it just never falls into it from time passing alone."""
    lesson = {"id": 1, "agent": "math", "metadata": {"held_back": True}}
    assert is_backlogged(lesson, "2026-08-18")


def test_due_lessons_excludes_a_held_back_lesson_due_today():
    """The actual point of the manual send-to-backlog feature: a parent
    can pull today's own due lesson out of Landon's view the instant they
    decide to, not just once its week eventually runs out."""
    lesson = _lesson(1, "math", "2026-08-11")
    lesson["metadata"]["held_back"] = True
    assert due_lessons([lesson], "2026-08-11") == []


# --- today_subject_status: one subject's row on Home's daily roster --------------


def _status_lesson(id, status, *, planned_for=None, done=None):
    metadata = {}
    if planned_for is not None:
        metadata["planned_for"] = planned_for
    if done is not None:
        metadata["student_done_on"] = done
    return {"id": id, "agent": "math", "status": status, "metadata": metadata}


def test_today_subject_status_prefers_a_pending_submission_over_anything_due():
    lessons = [
        _status_lesson(1, "submitted", planned_for="2026-08-11"),
        _status_lesson(2, "planned", planned_for="2026-08-11"),
    ]
    lesson, marker = today_subject_status(lessons, "2026-08-11")
    assert lesson["id"] == 1
    assert marker == "\U0001F4E4"


def test_today_subject_status_marks_a_sent_back_lesson_distinctly():
    lessons = [_status_lesson(1, "needs_revision", planned_for="2026-08-10")]
    lesson, marker = today_subject_status(lessons, "2026-08-11")
    assert lesson["id"] == 1
    assert marker == "↩️"


def test_today_subject_status_shows_an_empty_box_for_something_due_but_untouched():
    lessons = [_status_lesson(1, "planned", planned_for="2026-08-11")]
    lesson, marker = today_subject_status(lessons, "2026-08-11")
    assert lesson["id"] == 1
    assert marker == "⬜"


def test_today_subject_status_shows_a_green_check_once_fully_approved_today():
    """Nothing due, nothing pending, but he finished and a parent approved
    this same subject's lesson earlier today -- the roster should still
    show it, checked, rather than reading as if nothing had happened."""
    lessons = [_status_lesson(1, "completed", done="2026-08-11")]
    lesson, marker = today_subject_status(lessons, "2026-08-11")
    assert lesson["id"] == 1
    assert marker == "✅"


def test_today_subject_status_ignores_a_lesson_completed_on_an_earlier_day():
    """An old approved lesson from a previous day isn't "today's" status --
    it's not relevant to what's on his plate right now."""
    lessons = [_status_lesson(1, "completed", done="2026-08-05")]
    lesson, marker = today_subject_status(lessons, "2026-08-11")
    assert lesson is None
    assert marker == ""


def test_today_subject_status_points_to_an_unread_note_on_a_finished_lesson():
    """A finished lesson still carrying an approval note he hasn't read and
    replied to keeps the subject on the roster (📣) so he's sent to the lesson
    to read it -- even though it was approved on an earlier day."""
    lesson = {
        "id": 1, "agent": "math", "status": "completed",
        "metadata": {
            "student_done_on": "2026-08-05",  # earlier day: not "completed today"
            "writing_review": {"0": {
                "status": "approved",
                "approval_feedback": "Tighten the intro next time.",
                "approval_read_at": None,
            }},
        },
    }
    result, marker = today_subject_status([lesson], "2026-08-11")
    assert result["id"] == 1
    assert marker == "\U0001F4E3"  # 📣


def test_today_subject_status_drops_a_finished_lesson_once_its_note_is_read():
    lesson = {
        "id": 1, "agent": "math", "status": "completed",
        "metadata": {
            "student_done_on": "2026-08-05",
            "writing_review": {"0": {
                "status": "approved",
                "approval_feedback": "Tighten the intro.",
                "approval_read_at": "2026-08-06T09:00:00",
            }},
        },
    }
    result, marker = today_subject_status([lesson], "2026-08-11")
    assert result is None
    assert marker == ""


def test_today_subject_status_is_empty_when_nothing_is_set_up_for_this_subject():
    lesson, marker = today_subject_status([], "2026-08-11")
    assert lesson is None
    assert marker == ""


def test_today_subject_status_ignores_a_lesson_planned_for_a_later_day():
    lessons = [_status_lesson(1, "planned", planned_for="2026-08-14")]  # later this week
    lesson, marker = today_subject_status(lessons, "2026-08-11")
    assert lesson is None
    assert marker == ""


# --- board_for_week ----------------------------------------------------------------


@pytest.fixture()
def board_db(tmp_path):
    database = Database(tmp_path / "board.db")
    yield database
    database.close()


@pytest.fixture()
def board_student(board_db):
    student = board_db.ensure_default_student()
    board_db.seed_life_skills(student["id"])
    board_db.seed_coding_modules(student["id"])
    return student


def test_board_backlog_includes_older_parked_cards_past_a_small_page(board_db, board_student):
    """A family that loads several Khan courses can have hundreds of parked cards.
    The backlog sweep must not cap at a small page -- the EARLIEST-loaded card (an
    older course like Math) still has to surface, not fall off the end. Regression
    for: 'where did my math course go? its not in my backlog.'"""
    sid = board_student["id"]
    first_id = None
    for i in range(260):  # well past the old 200-row cap
        lid = board_db.save_lesson(
            student_id=sid, agent="khan", subject="math", topic=f"skill {i}",
            title=f"{i}. skill", payload={"activities": []},
            metadata={"held_back": True, "source": "khan", "khan_course_id": "c1"},
        )
        if first_id is None:
            first_id = lid  # the oldest (lowest id) -- the one a low cap would drop

    board = board_for_week(board_db, board_student, week_start())
    backlog_ids = {item["id"] for _, item in board["backlog"]}
    assert len(backlog_ids) >= 260
    assert first_id in backlog_ids


def test_board_buckets_every_story_type_by_its_own_day(board_db, board_student):
    """One of each story type, each on a different weekday -- confirms
    every branch of the aggregator reads its own item correctly, not just
    lessons (the one type every other weekly.py function already covers)."""
    monday = week_start()
    sid = board_student["id"]

    board_db.save_lesson(
        student_id=sid, agent="math", subject="math", topic="t", title="Math Lesson",
        payload={"activities": []},
        metadata={"planned_for": monday.isoformat(), "week_start": monday.isoformat()},
    )
    skills = board_db.list_life_skills(sid)
    board_db.schedule_life_skill(skills[0]["id"], monday.isoformat())

    modules = board_db.list_coding_modules(sid)
    board_db.schedule_coding_module(modules[0]["id"], (monday + timedelta(days=1)).isoformat())

    topic_id = board_db.add_choice_topic(sid, "Learn guitar chords")
    board_db.schedule_choice_topic(topic_id, (monday + timedelta(days=2)).isoformat())

    project_id = board_db.add_big_project(sid, "Stop-Motion Film")
    step_id = board_db.add_project_step(project_id, "Write the script", active=True)
    board_db.schedule_project_step(step_id, (monday + timedelta(days=3)).isoformat())

    entry_id = board_db.add_travel_entry(
        sid, "Wyoming", monday.isoformat(), title="Yellowstone", status="planned"
    )
    board_db.schedule_travel_entry(entry_id, (monday + timedelta(days=4)).isoformat())

    board = board_for_week(board_db, board_student, monday)

    assert [k for k, _ in board[monday.isoformat()]] == ["lesson", "life_skill"]
    assert [k for k, _ in board[(monday + timedelta(days=1)).isoformat()]] == ["coding_module"]
    assert [k for k, _ in board[(monday + timedelta(days=2)).isoformat()]] == ["choice_topic"]
    assert [k for k, _ in board[(monday + timedelta(days=3)).isoformat()]] == ["project_step"]
    assert [k for k, _ in board[(monday + timedelta(days=4)).isoformat()]] == ["travel_entry"]
    assert board["backlog"] == []


def test_board_day_groups_cards_by_course_type(board_db, board_student):
    """A day column reads as tidy clusters: subjects in epic order, and Khan
    cards grouped by their unit in lesson order -- not an interleaved pile."""
    from compass.agents import khan_card

    monday = week_start()
    sid = board_student["id"]
    # Two Khan units, created out of order, all assigned to Monday.
    beta = khan_card.create_course(
        board_db, board_student, subject="math", course="Beta",
        lessons=["B1", "B2"], minutes=30)["created"]
    alpha = khan_card.create_course(
        board_db, board_student, subject="math", course="Alpha",
        lessons=["A1", "A2"], minutes=30)["created"]
    for lid in beta + alpha:
        khan_card.assign_course_card(
            board_db, board_student, lid, day_iso=monday.isoformat(), generate_quiz=False)
    # A science and a math lesson on the same day.
    for agent in ("science", "math"):
        board_db.save_lesson(
            student_id=sid, agent=agent, subject=agent, topic="t", title=agent.title(),
            payload={"activities": []},
            metadata={"planned_for": monday.isoformat(), "week_start": monday.isoformat()},
        )

    column = board_for_week(board_db, board_student, monday)[monday.isoformat()]

    def label(item: dict) -> tuple:
        meta = item.get("metadata") or {}
        return (item.get("agent"), meta.get("khan_unit"), item.get("title"))

    assert [label(item) for _, item in column] == [
        ("math", None, "Math"),                    # core subjects first, in epic order
        ("science", None, "Science"),
        ("khan", "Alpha", "1. A1"),                # then Khan, grouped by unit...
        ("khan", "Alpha", "2. A2"),
        ("khan", "Beta", "1. B1"),                 # ...each unit in lesson order
        ("khan", "Beta", "2. B2"),
    ]


def test_board_puts_a_backlogged_lesson_in_backlog_not_its_stale_day(board_db, board_student):
    monday = week_start()
    sid = board_student["id"]
    lesson_id = board_db.save_lesson(
        student_id=sid, agent="science", subject="science", topic="t", title="Backyard Ecosystem",
        payload={"activities": []},
        metadata={"planned_for": monday.isoformat(), "week_start": monday.isoformat()},
    )
    board_db.send_to_backlog(lesson_id)

    board = board_for_week(board_db, board_student, monday)
    assert board[monday.isoformat()] == []
    assert [item["title"] for _, item in board["backlog"]] == ["Backyard Ecosystem"]


def test_board_puts_a_backlogged_life_skill_in_backlog_regardless_of_its_original_week(
    board_db, board_student
):
    """The interesting case: a skill parked from a completely different
    (past) week must still surface in the global Backlog bucket -- the
    `_for_week` queries alone would never find it, since its stale
    scheduled_for date falls outside the target week's own range."""
    monday = week_start()
    sid = board_student["id"]
    skills = board_db.list_life_skills(sid)
    skill_id = skills[0]["id"]
    board_db.schedule_life_skill(skill_id, (monday - timedelta(days=21)).isoformat())
    board_db.set_life_skill_active(skill_id, False)

    board = board_for_week(board_db, board_student, monday)
    assert [item["id"] for kind, item in board["backlog"] if kind == "life_skill"] == [skill_id]


def test_board_never_floods_backlog_with_the_untouched_catalog(board_db, board_student):
    """The actual bug this guards: life_skills/coding_modules are
    pre-seeded from a large starter catalog, the vast majority sitting
    inactive from the moment it's seeded simply because it was never
    unlocked -- not because a parent ever parked it. None of that should
    ever show up as board clutter."""
    board = board_for_week(board_db, board_student, week_start())
    assert board["backlog"] == []


def test_board_never_lets_a_weekend_date_fall_off_the_board_entirely(
    board_db, board_student
):
    """The actual bug this guards: the board's five day-columns are
    Monday-Friday only, so a story whose own date lands on a Saturday or
    Sunday used to match neither a day column nor "backlogged" (its
    active flag says it's not parked) -- falling through both branches of
    _place_scheduled and vanishing from the board outright, not even
    visible in the Backlog panel. Reported directly, and confirmed
    against a real lesson stuck exactly this way after a move-control bug
    reset its date to a Sunday: "i moved two math lessons from backlog to
    their own dates... and they have disappeared." Every story kind goes
    through the same _place_scheduled helper, so this is checked across
    more than just lessons -- the fix has to hold board-wide, not just
    for the one kind that happened to surface it.
    """
    monday = week_start()
    saturday = monday + timedelta(days=5)
    sunday = monday + timedelta(days=6)
    sid = board_student["id"]

    lesson_id = board_db.save_lesson(
        student_id=sid, agent="math", subject="math", topic="t", title="Stuck Lesson",
        payload={"activities": []},
        metadata={"planned_for": sunday.isoformat(), "week_start": monday.isoformat()},
    )
    skills = board_db.list_life_skills(sid)
    skill_id = skills[0]["id"]
    board_db.schedule_life_skill(skill_id, saturday.isoformat())

    board = board_for_week(board_db, board_student, monday)

    backlog_ids = {(kind, item["id"]) for kind, item in board["backlog"]}
    assert ("lesson", lesson_id) in backlog_ids
    assert ("life_skill", skill_id) in backlog_ids
    # And not double-placed anywhere else on the board.
    all_placed = [pair for day, items in board.items() for pair in items if day != "backlog"]
    assert ("lesson", lesson_id) not in {(k, i["id"]) for k, i in all_placed}
    assert ("life_skill", skill_id) not in {(k, i["id"]) for k, i in all_placed}


def test_board_excludes_a_completed_story_from_backlog(board_db, board_student):
    monday = week_start()
    sid = board_student["id"]
    skills = board_db.list_life_skills(sid)
    skill_id = skills[0]["id"]
    board_db.schedule_life_skill(skill_id, (monday - timedelta(days=21)).isoformat())
    board_db.set_life_skill_done(skill_id, True)
    board_db.set_life_skill_active(skill_id, False)

    board = board_for_week(board_db, board_student, monday)
    assert board["backlog"] == []


def test_board_surfaces_an_on_the_fly_lesson_on_today(board_db, board_student):
    """Reported directly: "there is not assigned work today for landon on the
    board but his home screen shows different?" An on-demand lesson (generated
    from a subject page, so no planned_for/week_start) is due today on Home but
    used to land on no day column at all. It must appear on today's column so
    the board and Home agree."""

    monday = week_start()
    # Anchor "today" to a weekday in-range so the assertion holds every day of
    # the week -- the board only has Mon-Fri columns, so on a weekend the real
    # date.today() isn't a column key and this would spuriously KeyError.
    today_iso = monday.isoformat()
    sid = board_student["id"]
    lesson_id = board_db.save_lesson(
        student_id=sid, agent="math", subject="math", topic="t",
        title="Order of Operations", payload={"activities": []},
        metadata={},  # on the fly: no planned_for, no week_start
    )

    board = board_for_week(board_db, board_student, monday, today=monday)
    assert ("lesson", lesson_id) in {(k, i["id"]) for k, i in board[today_iso]}
    # and not duplicated into the backlog
    assert ("lesson", lesson_id) not in {(k, i["id"]) for k, i in board["backlog"]}


def test_board_keeps_only_the_newest_on_the_fly_lesson_per_subject(board_db, board_student):
    """Matching Home's one-row-per-subject roster: two undated math lessons
    don't stack two math cards on today -- only the newest surfaces."""

    monday = week_start()
    # Anchor "today" to a weekday in-range (see the sibling test) so this holds
    # on weekends too, when the real date.today() is not a board column.
    today_iso = monday.isoformat()
    sid = board_student["id"]
    older = board_db.save_lesson(
        student_id=sid, agent="math", subject="math", topic="t",
        title="Older Math", payload={"activities": []}, metadata={},
    )
    newer = board_db.save_lesson(
        student_id=sid, agent="math", subject="math", topic="t",
        title="Newer Math", payload={"activities": []}, metadata={},
    )
    board = board_for_week(board_db, board_student, monday, today=monday)
    today_lesson_ids = {i["id"] for k, i in board[today_iso] if k == "lesson"}
    assert newer in today_lesson_ids
    assert older not in today_lesson_ids


def test_board_leaves_an_on_the_fly_lesson_off_a_week_that_isnt_todays(board_db, board_student):
    """An undated 'do it now' lesson is today's work, not a future week's plan
    -- viewing next week's board must not carry it along, since today isn't one
    of that week's day columns."""
    monday = week_start()
    next_monday = monday + timedelta(days=7)
    sid = board_student["id"]
    board_db.save_lesson(
        student_id=sid, agent="math", subject="math", topic="t",
        title="Order of Operations", payload={"activities": []}, metadata={},
    )
    board = board_for_week(board_db, board_student, next_monday)
    placed = [pair for day, items in board.items() for pair in items if day != "backlog"]
    assert placed == []


# --- epic_for / group_backlog_by_epic -----------------------------------------------


@pytest.mark.parametrize(
    "kind,item,expected",
    [
        ("lesson", {"agent": "math"}, "Math"),
        ("lesson", {"agent": "science"}, "Science"),
        ("lesson", {"agent": "english"}, "English"),
        ("lesson", {"agent": "history"}, "History"),
        ("lesson", {"agent": "life_skills"}, "Life Skills"),
        ("lesson", {"agent": "coding"}, "Life Skills"),
        ("life_skill", {}, "Life Skills"),
        ("coding_module", {}, "Life Skills"),
        ("choice_topic", {}, "Life Skills"),
        ("project_step", {}, "Big Projects"),
        ("travel_entry", {}, "Big Projects"),
    ],
)
def test_epic_for_every_board_kind(kind, item, expected):
    assert epic_for(kind, item) == expected


def test_group_backlog_by_epic_covers_every_epic_even_when_empty():
    grouped = group_backlog_by_epic([])
    assert set(grouped) == set(EPIC_ORDER)
    assert all(items == [] for items in grouped.values())


def test_group_backlog_by_epic_groups_life_skills_and_coding_together():
    """Both fold into the same Life Skills epic, same as the page they
    already share (pages/6_Life_Skills.py's Coding tab)."""
    backlog = [
        ("life_skill", {"id": 1, "title": "Grocery shop on a set budget"}),
        ("coding_module", {"id": 2, "title": "Build a random decision-maker"}),
        ("project_step", {"id": 3, "title": "Storyboard the opening scene"}),
    ]
    grouped = group_backlog_by_epic(backlog)
    assert [item["id"] for _, item in grouped["Life Skills"]] == [1, 2]
    assert [item["id"] for _, item in grouped["Big Projects"]] == [3]
    assert grouped["Math"] == []


def test_khan_cards_get_their_own_epic_so_the_backlog_shows_them():
    """Regression: a Khan card's agent is `khan`, which mapped to a 'Khan' epic
    that wasn't in EPIC_ORDER -- so backlog Khan cards were grouped into a bucket
    render_board_backlog never iterated, and vanished. It has its own epic now."""
    assert "Khan Academy" in EPIC_ORDER
    backlog = [
        ("lesson", {"id": 1, "agent": "khan", "subject": "math", "title": "Khan: Exponents"}),
        ("lesson", {"id": 2, "agent": "math", "subject": "math", "title": "Two-step equations"}),
    ]
    grouped = group_backlog_by_epic(backlog)
    assert [item["id"] for _, item in grouped["Khan Academy"]] == [1]
    assert [item["id"] for _, item in grouped["Math"]] == [2]
    # And it lands in an epic the Board actually renders.
    assert sum(len(grouped.get(e, [])) for e in EPIC_ORDER) == 2


def test_khan_backlog_groups_by_course_then_unit():
    """The Khan backlog nests course -> unit -> cards, courses and units in load
    order, cards in lesson order; uncoursed cards fall under 'Other Khan cards'."""
    from compass.weekly import group_khan_backlog_by_course_unit

    items = [
        ("lesson", {"id": 2, "metadata": {"khan_course_name": "Math", "khan_course": "Numbers", "khan_part": 1}}),
        ("lesson", {"id": 3, "metadata": {"khan_course_name": "Math", "khan_course": "Geometry", "khan_part": 1}}),
        ("lesson", {"id": 1, "metadata": {"khan_course_name": "Math", "khan_course": "Numbers", "khan_part": 2}}),
        ("lesson", {"id": 10, "metadata": {"khan_course_name": "English", "khan_course": "Vocabulary", "khan_part": 1}}),
        ("lesson", {"id": 50, "metadata": {}}),  # no course -> "Other Khan cards"
    ]
    grouped = group_khan_backlog_by_course_unit(items)
    assert [course for course, _ in grouped] == ["Math", "English", "Other Khan cards"]
    math_units = grouped[0][1]
    # Units are numbered by load order when no khan_unit_number is stored.
    assert [u for u, _ in math_units] == ["Unit 1: Numbers", "Unit 2: Geometry"]
    assert [c[1]["id"] for c in math_units[0][1]] == [2, 1]           # lesson order in unit
    assert grouped[2][0] == "Other Khan cards"


def test_khan_backlog_falls_back_to_subject_without_a_course_name():
    """Cards with no khan_course_name group by subject, so the backlog filter
    still works for courses loaded before that field existed."""
    from compass.weekly import group_khan_backlog_by_course_unit

    items = [
        ("lesson", {"id": 1, "subject": "math", "metadata": {"khan_unit": "Numbers", "khan_part": 1}}),
        ("lesson", {"id": 2, "subject": "science", "metadata": {"khan_unit": "Earth", "khan_part": 1}}),
    ]
    assert [c for c, _ in group_khan_backlog_by_course_unit(items)] == ["Math", "Science"]
