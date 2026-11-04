from pbp_bot.idempotency import LocalState, already_booked_on_site

PROPS = {
    "sessions": [{"id": 1, "lesson_date": "2026-11-09"}, {"id": 2, "lesson_date": "2026-11-10"},
                 {"id": 3, "lesson_date": "2026-11-11"}, {"id": 4, "lesson_date": "2026-11-12"}],
    "lesson_attendances": [
        {"clinic_lesson_id": 1, "deleted_at": None, "waitlist": False},
        {"clinic_lesson_id": 2, "deleted_at": "2026-11-01T00:00:00", "waitlist": False},  # cancelled
        {"clinic_lesson_id": 3, "deleted_at": None, "waitlist": True},  # waitlist only
    ],
}


def test_site_booked():
    assert already_booked_on_site(PROPS, "2026-11-09")


def test_site_not_booked_cancelled_waitlist_or_none():
    for d in ("2026-11-10", "2026-11-11", "2026-11-12", "2026-12-25"):
        assert not already_booked_on_site(PROPS, d)


def test_local_state(tmp_path):
    s = LocalState(tmp_path / "state" / "booked.json")
    assert not s.is_booked("morning", "2026-11-09")
    s.mark_booked("morning", "2026-11-09", "x")
    assert s.is_booked("morning", "2026-11-09")
    assert not s.is_booked("weekend", "2026-11-09")
