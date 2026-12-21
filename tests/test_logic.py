from datetime import datetime, timedelta, timezone
from app.logic import build_digest, build_plan, find_conflicts, in_quiet, parse_snooze
from app.models import Event, UserSettings


def ev(eid: int, title: str, sh: int, eh: int, tags=None, status="confirmed"):
    base = datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc)
    return Event(
        id=eid,
        user_id=1,
        external_id=f"e{eid}",
        title=title,
        description="",
        tags=tags or [],
        start_at=base + timedelta(hours=sh),
        end_at=base + timedelta(hours=eh),
        timezone="UTC",
        status=status,
    )


def test_quiet_hours():
    assert in_quiet(datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc), "UTC", "23:00", "08:00") is True
    assert in_quiet(datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc), "UTC", "23:00", "08:00") is False


def test_conflicts():
    c = find_conflicts([ev(1, "A", 10, 12), ev(2, "B", 11, 13)])
    assert len(c) == 1
    assert c[0][2] == datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)


def test_grouping():
    cfg = UserSettings(intervals=[15], quiet_start="23:00", quiet_end="08:00", keywords=["врач"], group_enabled=True, group_window_min=120)
    plan = build_plan([ev(1, "A", 10, 11), ev(2, "B", 11, 12)], cfg, "UTC")
    assert any(p["kind"] == "group" for p in plan)


def test_snooze():
    now = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    assert parse_snooze("+10", now, "UTC")[0] == "snooze"
    assert parse_snooze("+1ч", now, "UTC")[0] == "snooze"
    assert parse_snooze("завтра", now, "UTC")[0] == "snooze"
    assert parse_snooze("отмена", now, "UTC") == ("cancel", None)
    assert parse_snooze("обычный текст", now, "UTC") == ("ignored", None)


def test_digest_and_empty_calendar():
    now = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)
    assert "0 событий" in build_digest([], ["срочно"], now, "UTC")
    assert "Приоритетных: 1" in build_digest([ev(1, "Срочно", 20, 21, tags=["дедлайн"])], ["срочно"], now, "UTC")