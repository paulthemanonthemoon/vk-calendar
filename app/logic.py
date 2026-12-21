import re
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from app.models import Event, UserSettings


def _t(s: str) -> time:
    h, m = map(int, s.split(":"))
    return time(h, m)


def in_quiet(dt: datetime, tz: str, start: str, end: str) -> bool:
    cur = dt.astimezone(ZoneInfo(tz)).time()
    s, e = _t(start), _t(end)
    if s == e:
        return False
    return s <= cur < e if s < e else (cur >= s or cur < e)


def is_priority(ev: Event, keywords: list[str]) -> bool:
    text = f"{ev.title} {ev.description}".lower()
    tags = {t.lower() for t in (ev.tags or [])}
    return any(k.lower() in tags or k.lower() in text for k in keywords if k.strip())


def find_conflicts(events: list[Event]) -> list[tuple[Event, Event, datetime]]:
    active = sorted([e for e in events if e.status != "cancelled"], key=lambda e: (e.start_at, e.id))
    res = []
    for i in range(len(active)):
        for j in range(i + 1, len(active)):
            a, b = active[i], active[j]
            if b.start_at >= a.end_at:
                break
            res.append((a, b, min(a.start_at, b.start_at) - timedelta(hours=1)))
    return res


def parse_snooze(text: str, now: datetime, tz: str) -> tuple[str, datetime | None]:
    s = " ".join(text.strip().lower().split())
    if s in {"отмена", "cancel"}:
        return "cancel", None
    m = re.fullmatch(r"\+(\d{1,3})\s*(?:м|мин)?", s)
    if m:
        return "snooze", now + timedelta(minutes=int(m.group(1)))
    m = re.fullmatch(r"\+(\d{1,2})\s*(?:ч|час|часа|часов)", s)
    if m:
        return "snooze", now + timedelta(hours=int(m.group(1)))
    if s in {"завтра", "tomorrow"}:
        z = ZoneInfo(tz)
        d = (now.astimezone(z) + timedelta(days=1)).date()
        return "snooze", datetime.combine(d, time(9, 0), tzinfo=z).astimezone(timezone.utc)
    return "ignored", None


def build_plan(events: list[Event], cfg: UserSettings, tz: str) -> list[dict]:
    active = [e for e in events if e.status != "cancelled"]
    plan: list[dict] = []
    conflict_ids: set[int] = set()

    for a, b, warn_at in find_conflicts(active):
        conflict_ids.update((a.id, b.id))
        plan.append({
            "kind": "conflict",
            "event_ids": [a.id, b.id],
            "scheduled_for": warn_at,
            "text": f"Конфликт: {a.title} и {b.title}. Ответьте: отмена, +10, +1ч или завтра.",
        })

    items: list[tuple[Event, datetime]] = []
    for ev in active:
        if ev.id in conflict_ids:
            continue
        prio = is_priority(ev, cfg.keywords or [])
        for mins in sorted(set(cfg.intervals or [60, 15, 5])):
            dt = ev.start_at - timedelta(minutes=mins)
            if not prio and in_quiet(dt, tz, cfg.quiet_start, cfg.quiet_end):
                continue
            items.append((ev, dt))

    items.sort(key=lambda x: (x[1], x[0].start_at))
    z = ZoneInfo(tz)

    if not cfg.group_enabled:
        for ev, dt in items:
            plan.append({
                "kind": "single",
                "event_ids": [ev.id],
                "scheduled_for": dt,
                "text": f"{ev.start_at.astimezone(z).strftime('%H:%M')} — {ev.title}",
            })
        return plan

    win = timedelta(minutes=cfg.group_window_min)
    by_event: dict[int, tuple[Event, list[datetime]]] = {}
    for ev, dt in items:
        by_event.setdefault(ev.id, (ev, []))[1].append(dt)

    first_items = sorted(
        [(ev, min(dts)) for ev, dts in by_event.values()],
        key=lambda x: (x[1], x[0].start_at),
    )

    groups: list[list[tuple[Event, datetime]]] = []
    for item in first_items:
        if groups and item[1] - groups[-1][0][1] <= win:
            groups[-1].append(item)
        else:
            groups.append([item])

    for g in groups:
        dt = min(d for _, d in g)
        if len(g) == 1:
            ev, _ = g[0]
            text = f"{ev.start_at.astimezone(z).strftime('%H:%M')} — {ev.title}"
            kind = "single"
        else:
            lines = [
                f"{e.start_at.astimezone(z).strftime('%H:%M')} — {e.title}"
                for e, _ in sorted(g, key=lambda x: x[0].start_at)
            ]
            text = "Сводка:\n" + "\n".join(lines)
            kind = "group"
        plan.append({
            "kind": kind,
            "event_ids": sorted(e.id for e, _ in g),
            "scheduled_for": dt,
            "text": text,
        })
    return plan


def _as_tz(dt: datetime, tz: ZoneInfo) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).astimezone(tz)
    return dt.astimezone(tz)


def build_digest(events: list[Event], keywords: list[str], now: datetime, tz: str) -> str:
    z = ZoneInfo(tz)
    now_z = _as_tz(now, z)
    end = now_z + timedelta(days=7)
    week = sorted(
        [
            e for e in events
            if e.status != "cancelled" and now_z <= _as_tz(e.start_at, z) <= end
        ],
        key=lambda e: _as_tz(e.start_at, z),
    )
    prio = [e for e in week if is_priority(e, keywords)]
    free = []
    for i in range(7):
        day = (now_z + timedelta(days=i)).date()
        cur = datetime.combine(day, time(9, 0), tzinfo=z)
        day_end = datetime.combine(day, time(19, 0), tzinfo=z)
        for ev in [e for e in week if _as_tz(e.start_at, z).date() == day]:
            s = max(_as_tz(ev.start_at, z), cur)
            if s > cur:
                free.append(f"{day.strftime('%d.%m')} {cur.strftime('%H:%M')}-{s.strftime('%H:%M')}")
            cur = max(cur, _as_tz(ev.end_at, z))
        if cur < day_end:
            free.append(f"{day.strftime('%d.%m')} {cur.strftime('%H:%M')}-{day_end.strftime('%H:%M')}")
    lines = [
        f"План на 7 дней: {len(week)} событий",
        f"Приоритетных: {len(prio)}",
        "Свободные окна: " + (", ".join(free[:5]) if free else "нет"),
    ]
    return "\n".join(lines)