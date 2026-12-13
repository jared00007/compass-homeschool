"""Light enrichment tracks -- Art & Music and Movement / PE / Health.

A quick, AI-generated activity he just does; when he taps 'I did it,' it logs
time to the WA subject it covers and counts as a day's enrichment block.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import compass.ui as ui
from compass import auth, config, pacing
from compass.agents import enrichment
from compass.storage.db import Database


class _Rec:
    """A minimal `st` stand-in that records the strings it would render."""

    session_state: dict = {}

    def __init__(self, written):
        self._written = written

    def __getattr__(self, _name):
        def record(*args, **kwargs):
            for arg in args:
                if isinstance(arg, str):
                    self._written.append(arg)
            return self
        return record

    def __getitem__(self, _index):
        return self

    def __iter__(self):
        return iter([self, self])

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __bool__(self):
        return False

REPO_ROOT = Path(__file__).resolve().parent.parent
HOME_PATH = str(REPO_ROOT / "Home.py")
MISSION_CONTROL_PATH = str(REPO_ROOT / "pages" / "14_Mission_Control.py")


@pytest.fixture()
def db(tmp_path):
    database = Database(tmp_path / "enrich.db")
    yield database
    database.close()


@pytest.fixture()
def student(db):
    return db.ensure_default_student()


def an_activity_payload(**overrides):
    payload = {
        "title": "3-panel comic",
        "overview": "Draw a quick comic strip.",
        "what_to_do": "Fold a page into three, draw a joke across the panels.",
        "materials": ["paper", "pencil"],
        "estimated_minutes": 30,
        "_usage": {"input_tokens": 2, "output_tokens": 3, "model": "claude-opus-5"},
    }
    payload.update(overrides)
    return payload


def _generate(db, student, track, payload=None):
    with patch("compass.agents.enrichment.generate_lesson", return_value=payload or an_activity_payload()):
        return enrichment.generate_activity(db, student, track)


def test_generate_activity_persists_and_is_costed(db, student):
    for track in ("art_music", "movement"):
        lesson_id = _generate(db, student, track)
        activity = db.get_lesson(lesson_id)
        assert activity["agent"] == track
        assert activity["subject"] == config.ENRICHMENT_TRACKS[track]["subject"]
        assert activity["metadata"]["enrichment"] is True

    start, end = db.school_year_bounds()
    costed = {u["agent"] for u in db.lesson_usage_between(student["id"], start, end)}
    assert {"art_music", "movement"} <= costed


def test_unknown_track_raises(db, student):
    with pytest.raises(ValueError):
        enrichment.generate_activity(db, student, "underwater_basket_weaving")


def test_generated_card_is_scheduled_and_lands_on_the_board(db, student, monkeypatch):
    """An enrichment card is a first-class board card now: it's stamped with
    today's date so it sits on a weekday column (schedulable + movable), not just
    the undated 'today, newest-only' fallback. Reported: 'i want those cards just
    like all other cards ... so i can move them around.'

    Generation date is pinned to a weekday: the board only has Mon-Fri columns, so
    a card generated on a real-world weekend would have no column to land on -- a
    property of the board, not a regression -- and that must not flake the test."""
    import datetime as _dt

    from compass import weekly

    this_week_monday = _dt.date.today() - _dt.timedelta(days=_dt.date.today().weekday())
    wednesday = this_week_monday + _dt.timedelta(days=2)  # always a weekday

    class _FixedDate(_dt.date):
        @classmethod
        def today(cls):
            return cls(wednesday.year, wednesday.month, wednesday.day)

    monkeypatch.setattr("compass.agents.enrichment.date", _FixedDate)

    lesson_id = _generate(db, student, "art_music")
    meta = db.get_lesson(lesson_id)["metadata"]
    assert meta["planned_for"] == wednesday.isoformat()
    assert meta["week_start"] == this_week_monday.isoformat()

    board = weekly.board_for_week(db, student, this_week_monday)
    on_a_day = any(
        i.get("id") == lesson_id
        for day, items in board.items() if day != "backlog"
        for _k, i in items
    )
    assert on_a_day, "the art card should sit on a board day column"
    # and it still surfaces in his do-it enrichment block on its day
    due = weekly.due_lessons(
        db.list_enrichment_activities(student["id"], "art_music", include_done=False),
        wednesday.isoformat(),
    )
    assert any(a["id"] == lesson_id for a in due)


def test_art_card_seed_prompt_seeds_off_a_skill():
    """The editable art-card shell mentions a seed skill when given, and is the
    generic maker prompt otherwise."""
    base = enrichment.art_card_seed_prompt()
    assert "MAKE" in base.upper() and "polish" in base.lower()
    seeded = enrichment.art_card_seed_prompt("Storyboarding")
    assert "Storyboarding" in seeded


def test_generate_activity_passes_the_parent_instructions(db, student):
    """A tweaked prompt is threaded into the generation's system prompt."""
    seen = {}

    def _fake(system, user_prompt, schema, effort):
        seen["system"] = system
        return an_activity_payload()

    with patch("compass.agents.enrichment.generate_lesson", side_effect=_fake):
        enrichment.generate_activity(
            db, student, "art_music", instructions="Base it on perspective drawing."
        )
    assert "perspective drawing" in seen["system"]


def test_art_reflection_lands_in_the_instructional_record(db, student):
    """An art card's one-line reflection is folded into its logged activity's
    description, so the parent sees it in the record."""
    art = _generate(db, student, "art_music")
    db.complete_enrichment_activity(
        art, student["id"], reflection="Drew 3 chairs; next time I'd add wheels."
    )
    act = [a for a in db.list_activities(student["id"]) if a["source"] == "art_music"][0]
    assert "add wheels" in act["description"]


def test_save_list_and_delete_art_prompts(db, student):
    """The parent's reusable art-prompt library: save, list (name order), update
    in place under the same name, and delete."""
    sid = student["id"]
    assert db.list_art_prompts(sid) == []
    db.save_art_prompt(sid, "Linework", "body v1")
    db.save_art_prompt(sid, "Comics", "panels")
    assert [p["name"] for p in db.list_art_prompts(sid)] == ["Comics", "Linework"]

    db.save_art_prompt(sid, "Linework", "body v2")  # same name -> update, no new row
    got = {p["name"]: p["body"] for p in db.list_art_prompts(sid)}
    assert got["Linework"] == "body v2"
    assert len(db.list_art_prompts(sid)) == 2

    db.delete_art_prompt(sid, "Comics")
    assert [p["name"] for p in db.list_art_prompts(sid)] == ["Linework"]


def test_art_prompt_examples_ship_a_schema_aware_starter():
    """A built-in starter exists and is written to map onto the card's fields
    (so its headings don't just pile into one block)."""
    assert enrichment.ART_PROMPT_EXAMPLES
    body = next(iter(enrichment.ART_PROMPT_EXAMPLES.values()))
    assert "POP OF COLOR" in body
    assert "what_to_do" in body  # the field-mapping guidance


def test_replace_mode_lets_a_saved_brief_govern_the_prompt(db, student):
    """In replace mode the parent's brief IS the system prompt and the default
    'rough is the point' maker framing is dropped, so a disciplined prompt wins."""
    seen = {}

    def _fake(system, user_prompt, schema, effort):
        seen["system"] = system
        return an_activity_payload()

    with patch("compass.agents.enrichment.generate_lesson", side_effect=_fake):
        enrichment.generate_activity(
            db, student, "art_music",
            instructions="POP OF COLOR RULE: only a glowing lightsaber.",
            instructions_mode="replace",
        )
    assert "POP OF COLOR RULE" in seen["system"]
    assert "overrides any default framing" in seen["system"]
    assert "ROUGH IS THE POINT" not in seen["system"]


def test_art_photo_saves_and_reads_back(db, student):
    """The optional photo of what he made round-trips, and re-uploading replaces
    it rather than stacking a second row."""
    art = _generate(db, student, "art_music")
    db.save_enrichment_photo(art, "sketch.png", b"\x89PNG-fake", "image/png")
    photo = db.get_enrichment_photo(art)
    assert photo is not None
    assert photo["filename"] == "sketch.png"
    assert bytes(photo["content"]) == b"\x89PNG-fake"

    db.save_enrichment_photo(art, "redo.jpg", b"jpeg-bytes", "image/jpeg")
    photo2 = db.get_enrichment_photo(art)
    assert photo2["filename"] == "redo.jpg"
    assert bytes(photo2["content"]) == b"jpeg-bytes"


def test_completing_with_a_photo_stores_it_and_the_reflection(db, student):
    """Turning an art card in with a photo stores the image and keeps the
    reflection on the lesson metadata (so the gallery reads it straight off)."""
    art = _generate(db, student, "art_music")
    db.complete_enrichment_activity(
        art, student["id"],
        reflection="Built a cardboard robot.",
        photo=("robot.jpg", b"img-bytes", "image/jpeg"),
    )
    photo = db.get_enrichment_photo(art)
    assert photo is not None and bytes(photo["content"]) == b"img-bytes"
    assert db.get_lesson(art)["metadata"]["reflection"] == "Built a cardboard robot."


def test_turning_in_with_no_photo_still_completes(db, student):
    """The photo is always optional -- a card turns in fine on the reflection
    alone, with no photo stored."""
    art = _generate(db, student, "art_music")
    db.complete_enrichment_activity(art, student["id"], reflection="Just a doodle.")
    assert db.get_lesson(art)["status"] == "completed"
    assert db.get_enrichment_photo(art) is None


def test_art_gallery_shows_a_finished_card_with_its_reflection(db, student, monkeypatch):
    """The parent gallery lists finished art cards with his one-line reflection;
    an unfinished card (or none) shows only the empty-state hint."""
    written: list[str] = []
    monkeypatch.setattr(ui, "st", _Rec(written))
    ui.render_art_gallery(db, student)
    assert "finished art cards will show here" in "\n".join(written)

    monkeypatch.undo()
    art = _generate(db, student, "art_music", an_activity_payload(title="Robot sketch"))
    db.complete_enrichment_activity(
        art, student["id"], reflection="Cardboard robot!",
        photo=("r.png", b"png", "image/png"),
    )
    written = []
    monkeypatch.setattr(ui, "st", _Rec(written))
    ui.render_art_gallery(db, student)
    page = "\n".join(written)
    assert "Robot sketch" in page
    assert "Cardboard robot!" in page


def test_completing_credits_the_subject_and_counts_as_enrichment(db, student):
    today = date.today().isoformat()
    art = _generate(db, student, "art_music")
    assert db.enrichment_done_on(student["id"], today) == 0  # not done yet

    db.complete_enrichment_activity(art, student["id"])
    assert db.get_lesson(art)["status"] == "completed"
    assert db.enrichment_done_on(student["id"], today) == 1

    acts = [a for a in db.list_activities(student["id"]) if a["source"] == "art_music"]
    assert len(acts) == 1 and acts[0]["minutes"] == 30
    cur = db.conn.execute(
        "SELECT subject, SUM(minutes) m FROM activity_subject_credits GROUP BY subject"
    )
    assert dict((r["subject"], r["m"]) for r in cur.fetchall()) == {"art_and_music": 30}

    # Re-completing never stacks a second block of hours.
    db.complete_enrichment_activity(art, student["id"])
    acts = [a for a in db.list_activities(student["id"]) if a["source"] == "art_music"]
    assert len(acts) == 1


def test_an_enrichment_block_helps_make_a_full_day(db, student):
    today = date.today().isoformat()
    pacing.set_day_target(db, 0, 1)  # a full day here is just one enrichment block
    assert pacing.day_plan(db, student["id"], today).is_full_day is False
    art = _generate(db, student, "art_music")
    db.complete_enrichment_activity(art, student["id"])
    assert pacing.day_plan(db, student["id"], today).is_full_day is True


def test_future_scheduled_enrichment_waits_and_does_not_pile_on_today(db, student, monkeypatch):
    """Reported: art/music + movement generated and scheduled for other days all
    sat on his Today page. Home now day-filters them like the lesson roster -- a
    future one waits for its day, a today one still shows."""
    today = date.today()
    today_iso = today.isoformat()
    tomorrow_iso = (today + timedelta(days=1)).isoformat()

    a_today = _generate(db, student, "art_music", an_activity_payload(title="Today art"))
    a_future = _generate(db, student, "movement", an_activity_payload(title="Future move"))
    db.reschedule_lesson(a_today, today_iso)
    db.reschedule_lesson(a_future, tomorrow_iso)

    written: list[str] = []
    monkeypatch.setattr(ui, "st", _Rec(written))
    ui.render_enrichment_activities(db, student, today_iso)
    page = "\n".join(written)

    assert "Today art" in page
    assert "Future move" not in page


def _open(monkeypatch, db_path, page_path, *, as_parent):
    st.cache_resource.clear()
    monkeypatch.setattr(config, "DEFAULT_DB_PATH", db_path)
    at = AppTest.from_file(HOME_PATH)
    if as_parent:
        at.session_state["parent_unlocked"] = True
    at.run(timeout=30)
    if page_path != HOME_PATH:
        at.switch_page(page_path)
        at.run(timeout=30)
    assert not at.exception, [e.message for e in at.exception]
    return at


def test_home_shows_and_completes_an_enrichment_activity(monkeypatch, tmp_path):
    db_path = tmp_path / "enrich.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    auth.set_pin(db, "1234")
    db.set_setting("first_day_celebrated_start", db.school_year_bounds()[0])
    lesson_id = _generate(db, student, "movement")
    db.close()

    at = _open(monkeypatch, db_path, HOME_PATH, as_parent=False)
    body = " ".join(m.value for m in at.markdown)
    assert "comic" in body.lower() or "Movement" in body

    at.button(key=f"enrich_done_{lesson_id}").click().run()
    assert not at.exception, [e.message for e in at.exception]

    db2 = Database(db_path)
    assert db2.get_lesson(lesson_id)["status"] == "completed"
    assert db2.enrichment_done_on(student["id"], date.today().isoformat()) == 1
    db2.close()


def test_mission_control_generates_an_enrichment_activity(monkeypatch, tmp_path):
    db_path = tmp_path / "enrich.db"
    db = Database(db_path)
    student = db.ensure_default_student()
    db.close()

    monkeypatch.setattr("compass.agents.api_available", lambda: (True, "Ready."))
    at = _open(monkeypatch, db_path, MISSION_CONTROL_PATH, as_parent=True)
    # Enrichment lives on the Setup view now.
    [b for b in at.button if (b.key or "") == "mc_viewbtn_setup"][0].click().run()
    with patch("compass.agents.enrichment.generate_lesson", return_value=an_activity_payload()):
        # Art has its own generator now (editable prompt + Pixar seed).
        at.button(key="art_card_make").click().run()
    assert not at.exception, [e.message for e in at.exception]

    db2 = Database(db_path)
    assert len(db2.list_enrichment_activities(student["id"], "art_music")) == 1
    db2.close()
