import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.clients import exchange_oauth_code, fetch_external_events, send_vk
from app.config import settings
from app.db import Base, SessionLocal, encrypt, engine, get_db
from app.logic import build_digest, build_plan, parse_snooze
from app.models import CalendarConnection, Event, JobState, Notification, User, UserSettings

logging.basicConfig(level=logging.INFO, format='{"ts":"%(asctime)s","level":"%(levelname)s","msg":"%(message)s"}')


class UserIn(BaseModel):
    external_id: str
    vk_user_id: int = Field(gt=0)
    timezone: str = "Europe/Moscow"
    access_token: str = "token"


class OAuthExchangeIn(BaseModel):
    code: str
    redirect_uri: str = "http://127.0.0.1:8000/oauth/callback"


class SettingsIn(BaseModel):
    intervals: list[int] = Field(min_length=3)
    quiet_start: str = Field(pattern=r"^\d{2}:\d{2}$")
    quiet_end: str = Field(pattern=r"^\d{2}:\d{2}$")
    keywords: list[str] = Field(default_factory=list)
    group_enabled: bool = True
    group_window_min: int = Field(ge=15, le=720)
    digest_enabled: bool = True


class EventIn(BaseModel):
    external_id: str
    title: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    start_at: datetime
    end_at: datetime
    timezone: str = "Europe/Moscow"
    status: str = "confirmed"


class VKCallbackIn(BaseModel):
    type: str
    secret: str | None = None
    object: dict = Field(default_factory=dict)


def _check_api_key(x_api_key: str) -> None:
    if settings.api_key and x_api_key != settings.api_key:
        raise HTTPException(status_code=401, detail="Unauthorized")


def _check_user_access(user_id: int, x_api_key: str, x_user_id: str) -> None:
    _check_api_key(x_api_key)
    if x_user_id and x_user_id != str(user_id):
        raise HTTPException(status_code=403, detail="Forbidden")


def _apply_sync_events(db: Session, user: User, items: list[EventIn]) -> tuple[int, int]:
    cfg = db.scalar(select(UserSettings).where(UserSettings.user_id == user.id)) or UserSettings(user_id=user.id)

    preserved_event_ids: set[int] = set()
    snoozed_by_event: dict[int, datetime] = {}

    for n in db.scalars(select(Notification).where(Notification.user_id == user.id)).all():
        reply = (n.user_reply or "").strip().lower()
        if n.status == "cancelled" and reply in {"отмена", "cancel"}:
            preserved_event_ids.update(n.event_ids or [])
        elif n.status == "pending" and reply:
            for eid in (n.event_ids or []):
                prev = snoozed_by_event.get(eid)
                if prev is None or n.scheduled_for > prev:
                    snoozed_by_event[eid] = n.scheduled_for

    for item in items:
        ev = db.scalar(select(Event).where(Event.user_id == user.id, Event.external_id == item.external_id))
        if ev is None:
            db.add(Event(
                user_id=user.id,
                external_id=item.external_id,
                title=item.title,
                description=item.description,
                tags=item.tags,
                start_at=item.start_at.astimezone(timezone.utc),
                end_at=item.end_at.astimezone(timezone.utc),
                timezone=item.timezone,
                status=item.status,
            ))
        else:
            ev.title = item.title
            ev.description = item.description
            ev.tags = item.tags
            ev.start_at = item.start_at.astimezone(timezone.utc)
            ev.end_at = item.end_at.astimezone(timezone.utc)
            ev.timezone = item.timezone
            if ev.status != "cancelled" or ev.id not in preserved_event_ids:
                ev.status = item.status
    db.flush()

    for n in db.scalars(select(Notification).where(Notification.user_id == user.id, Notification.status == "pending")).all():
        if not (n.user_reply or "").strip():
            n.status = "cancelled"

    plan = build_plan(db.scalars(select(Event).where(Event.user_id == user.id)).all(), cfg, user.timezone)
    planned_count = 0
    for p in plan:
        eids = p["event_ids"] or []
        if preserved_event_ids.intersection(eids):
            continue
        scheduled = p["scheduled_for"]
        overrides = [snoozed_by_event[eid] for eid in eids if eid in snoozed_by_event]
        if overrides:
            scheduled = max(overrides)
        db.add(Notification(user_id=user.id, kind=p["kind"], event_ids=eids, text=p["text"], scheduled_for=scheduled))
        planned_count += 1
    db.commit()
    return len(items), planned_count


async def dispatch_pending_notifications():
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        pending = db.scalars(
            select(Notification)
            .where(Notification.status == "pending", Notification.scheduled_for <= now)
            .order_by(Notification.scheduled_for.asc(), Notification.id.asc())
        ).all()
        for n in pending:
            user = db.get(User, n.user_id)
            if not user:
                continue
            try:
                await send_vk(user.vk_user_id, n.text, db)
                n.status = "sent"
                n.sent_at = now
                n.error = None
            except Exception as exc:
                n.status = "failed"
                n.error = str(exc)
            db.commit()
    finally:
        db.close()


async def run_periodic_sync():
    db = SessionLocal()
    try:
        for user in db.scalars(select(User)).all():
            conn = db.scalar(select(CalendarConnection).where(CalendarConnection.user_id == user.id))
            if not conn or not conn.encrypted_token:
                continue
            raw_items = await fetch_external_events(conn.encrypted_token, conn.last_synced_at)
            if not raw_items:
                continue
            parsed = [EventIn.model_validate(x) for x in raw_items]
            _apply_sync_events(db, user, parsed)
            conn.last_synced_at = datetime.now(timezone.utc)
            db.commit()
    finally:
        db.close()


async def run_weekly_digests():
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        for user in db.scalars(select(User)).all():
            cfg = db.scalar(select(UserSettings).where(UserSettings.user_id == user.id))
            if not cfg or not cfg.digest_enabled:
                continue
            local = now.astimezone(ZoneInfo(user.timezone))
            y, w, _ = local.isocalendar()
            period = f"{y}-W{w:02d}"
            state = db.get(JobState, f"digest_{user.id}")
            if state and state.last_period == period:
                continue
            if (local.hour, local.minute) < (settings.digest_hour, settings.digest_minute) and state is None:
                continue
            events = db.scalars(select(Event).where(Event.user_id == user.id)).all()
            text = build_digest(events, cfg.keywords or [], now, user.timezone)
            n = Notification(user_id=user.id, kind="digest", event_ids=[e.id for e in events], text=text, scheduled_for=now)
            db.add(n)
            db.flush()
            try:
                await send_vk(user.vk_user_id, text, db)
                n.status = "sent"
                n.sent_at = now
                n.error = None
            except Exception as e:
                n.status = "failed"
                n.error = str(e)
            if state:
                state.last_period = period
            else:
                db.add(JobState(name=f"digest_{user.id}", last_period=period))
            db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(dispatch_pending_notifications, "interval", minutes=1, id="dispatch", replace_existing=True)
    scheduler.add_job(run_periodic_sync, "interval", minutes=15, id="sync", replace_existing=True)
    scheduler.add_job(run_weekly_digests, "interval", minutes=15, id="digest", replace_existing=True)
    scheduler.start()
    try:
        yield
    finally:
        scheduler.shutdown(wait=False)


app = FastAPI(title="VK Calendar Notifier", version="1.0.0", lifespan=lifespan)


def _user(db: Session, user_id: int) -> User:
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="User not found")
    return u


@app.post("/api/v1/users", status_code=201)
def create_user(payload: UserIn, db: Session = Depends(get_db)):
    if db.scalar(select(User).where(User.external_id == payload.external_id)):
        raise HTTPException(status_code=409, detail="User exists")
    u = User(external_id=payload.external_id, vk_user_id=payload.vk_user_id, timezone=payload.timezone)
    db.add(u)
    db.flush()
    db.add(UserSettings(user_id=u.id))
    db.add(CalendarConnection(user_id=u.id, encrypted_token=encrypt(payload.access_token)))
    db.commit()
    db.refresh(u)
    return {"id": u.id, "external_id": u.external_id, "vk_user_id": u.vk_user_id, "timezone": u.timezone}


@app.post("/api/v1/users/{user_id}/oauth/exchange")
async def oauth_exchange(
    user_id: int,
    payload: OAuthExchangeIn,
    db: Session = Depends(get_db),
    x_api_key: str = Header(default=""),
    x_user_id: str = Header(default=""),
):
    _check_user_access(user_id, x_api_key, x_user_id)
    u = _user(db, user_id)
    tokens = await exchange_oauth_code(payload.code, payload.redirect_uri)
    conn = db.scalar(select(CalendarConnection).where(CalendarConnection.user_id == u.id))
    if not conn:
        conn = CalendarConnection(user_id=u.id, encrypted_token=encrypt(tokens["access_token"]))
        db.add(conn)
    else:
        conn.encrypted_token = encrypt(tokens["access_token"])
    db.commit()
    return {"status": "ok"}


@app.put("/api/v1/users/{user_id}/settings")
def update_settings(
    user_id: int,
    payload: SettingsIn,
    db: Session = Depends(get_db),
    x_api_key: str = Header(default=""),
    x_user_id: str = Header(default=""),
):
    _check_user_access(user_id, x_api_key, x_user_id)
    _user(db, user_id)
    cfg = db.scalar(select(UserSettings).where(UserSettings.user_id == user_id))
    if not cfg:
        cfg = UserSettings(user_id=user_id)
        db.add(cfg)
    for k, v in payload.model_dump().items():
        setattr(cfg, k, v)
    db.commit()
    return {"status": "ok"}


@app.post("/api/v1/users/{user_id}/events/sync")
def sync_events(
    user_id: int,
    items: list[EventIn],
    db: Session = Depends(get_db),
    x_api_key: str = Header(default=""),
    x_user_id: str = Header(default=""),
):
    _check_user_access(user_id, x_api_key, x_user_id)
    u = _user(db, user_id)
    synced, planned = _apply_sync_events(db, u, items)
    return {"synced": synced, "planned": planned}


@app.get("/api/v1/users/{user_id}/history/events")
def events_history(
    user_id: int,
    db: Session = Depends(get_db),
    x_api_key: str = Header(default=""),
    x_user_id: str = Header(default=""),
):
    _check_user_access(user_id, x_api_key, x_user_id)
    _user(db, user_id)
    rows = db.scalars(select(Event).where(Event.user_id == user_id).order_by(Event.start_at.desc())).all()
    return [{"id": e.id, "title": e.title, "start_at": e.start_at, "end_at": e.end_at, "status": e.status} for e in rows]


@app.get("/api/v1/users/{user_id}/history/notifications")
def notifications_history(
    user_id: int,
    db: Session = Depends(get_db),
    x_api_key: str = Header(default=""),
    x_user_id: str = Header(default=""),
):
    _check_user_access(user_id, x_api_key, x_user_id)
    _user(db, user_id)
    rows = db.scalars(select(Notification).where(Notification.user_id == user_id).order_by(Notification.scheduled_for.desc())).all()
    return [
        {"id": n.id, "kind": n.kind, "status": n.status, "scheduled_for": n.scheduled_for, "text": n.text, "user_reply": n.user_reply}
        for n in rows
    ]


@app.post("/api/v1/vk/callback")
async def vk_callback(payload: VKCallbackIn, db: Session = Depends(get_db)):
    if settings.vk_secret and payload.secret != settings.vk_secret:
        raise HTTPException(status_code=403, detail="Invalid secret")
    if payload.type == "confirmation":
        return settings.vk_confirmation_code
    if payload.type == "message_new":
        msg = payload.object.get("message", {})
        user = db.scalar(select(User).where(User.vk_user_id == msg.get("from_id")))
        if not user:
            return "ok"
        raw_text = msg.get("text", "")
        action, new_dt = parse_snooze(raw_text, datetime.now(timezone.utc), user.timezone)
        if action == "ignored":
            return "ok"
        reply_msg = msg.get("reply_message") or {}
        target_id = reply_msg.get("payload_notification_id") or msg.get("notification_id")
        target = db.get(Notification, target_id) if target_id else None
        if not target or target.user_id != user.id:
            target = db.scalar(
                select(Notification)
                .where(Notification.user_id == user.id, Notification.status.in_(["sent", "pending"]))
                .order_by(Notification.id.desc())
            )
        if target:
            target.user_reply = raw_text
            if action == "cancel":
                target.status = "cancelled"
                for eid in (target.event_ids or []):
                    ev = db.get(Event, eid)
                    if ev and ev.user_id == user.id:
                        ev.status = "cancelled"
                reply = "Напоминание отменено."
            else:
                target.scheduled_for = new_dt
                target.status = "pending"
                reply = f"Отложено до {new_dt.isoformat()}."
            db.commit()
            try:
                await send_vk(user.vk_user_id, reply, db)
            except Exception:
                pass
    return "ok"