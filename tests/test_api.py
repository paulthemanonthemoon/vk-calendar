from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import app.models  # noqa: F401
from app.config import settings
from app.db import Base, get_db
from app.main import app

engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def override_get_db():
    db = TestingSession()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db
client = TestClient(app)


def setup_function():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _headers():
    return {"X-API-Key": settings.api_key} if settings.api_key else {}


def test_sync_preserves_snooze_and_cancel():
    r = client.post("/api/v1/users", json={
        "external_id": "u1",
        "vk_user_id": 12345,
        "timezone": "UTC",
        "access_token": "tok",
    })
    assert r.status_code == 201
    uid = r.json()["id"]

    start = datetime.now(timezone.utc) + timedelta(hours=3)
    end = start + timedelta(hours=1)
    events = [{
        "external_id": "e1",
        "title": "Встреча",
        "start_at": start.isoformat(),
        "end_at": end.isoformat(),
        "timezone": "UTC",
        "status": "confirmed",
    }]

    r = client.post(f"/api/v1/users/{uid}/events/sync", json=events, headers=_headers())
    assert r.status_code == 200
    assert r.json()["planned"] >= 1

    r = client.post("/api/v1/vk/callback", json={
        "type": "message_new",
        "secret": settings.vk_secret or None,
        "object": {"message": {"from_id": 12345, "text": "отмена"}},
    })
    assert r.status_code == 200

    client.post(f"/api/v1/users/{uid}/events/sync", json=events, headers=_headers())
    hist = client.get(f"/api/v1/users/{uid}/history/events", headers=_headers()).json()
    assert hist[0]["status"] == "cancelled"


def test_unauthorized_and_snooze_persistence():
    if settings.api_key:
        r = client.get("/api/v1/users/1/history/events", headers={"X-API-Key": "wrong"})
        assert r.status_code == 401

    r = client.post("/api/v1/users", json={
        "external_id": "u2",
        "vk_user_id": 67890,
        "timezone": "UTC",
        "access_token": "tok",
    })
    uid = r.json()["id"]

    start = datetime.now(timezone.utc) + timedelta(hours=2)
    end = start + timedelta(hours=1)
    events = [{
        "external_id": "e2",
        "title": "Созвон",
        "start_at": start.isoformat(),
        "end_at": end.isoformat(),
        "timezone": "UTC",
        "status": "confirmed",
    }]

    client.post(f"/api/v1/users/{uid}/events/sync", json=events, headers=_headers())
    notif_hist = client.get(f"/api/v1/users/{uid}/history/notifications", headers=_headers()).json()
    target_id = notif_hist[0]["id"]

    r = client.post("/api/v1/vk/callback", json={
        "type": "message_new",
        "secret": settings.vk_secret or None,
        "object": {
            "message": {
                "from_id": 67890,
                "text": "+10",
                "reply_message": {"payload_notification_id": target_id},
            }
        },
    })
    assert r.status_code == 200

    client.post(f"/api/v1/users/{uid}/events/sync", json=events, headers=_headers())
    after = client.get(f"/api/v1/users/{uid}/history/notifications", headers=_headers()).json()
    assert any(n["user_reply"] == "+10" and n["status"] == "pending" for n in after)

def test_forbidden_cross_user_access():
    r = client.post("/api/v1/users", json={
        "external_id": "u3",
        "vk_user_id": 11111,
        "timezone": "UTC",
        "access_token": "tok",
    })
    uid = r.json()["id"]

    headers = _headers()
    headers["X-User-ID"] = str(uid + 999)
    res = client.get(f"/api/v1/users/{uid}/history/events", headers=headers)
    assert res.status_code == 403