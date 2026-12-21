import asyncio
import logging
from datetime import datetime, timezone
from typing import Any
import httpx
from sqlalchemy.orm import Session
from app.config import settings
from app.db import decrypt

logger = logging.getLogger(__name__)


async def send_vk(vk_user_id: int, text: str, db: Session | None = None) -> None:
    if not settings.vk_token:
        logger.info("vk_dry_run vk_user_id=%s text=%s", vk_user_id, text)
        return

    url = "https://api.vk.com/method/messages.send"
    params = {
        "access_token": settings.vk_token,
        "v": settings.vk_api_version,
        "user_id": vk_user_id,
        "random_id": int(datetime.now(timezone.utc).timestamp() * 1_000_000) % 2_147_483_647,
        "message": text,
    }

    last_err: Exception | None = None
    async with httpx.AsyncClient(timeout=10.0) as client:
        for attempt in range(3):
            try:
                resp = await client.post(url, data=params)
                resp.raise_for_status()
                data = resp.json()
                if "error" in data:
                    raise RuntimeError(f"VK API error: {data['error']}")
                return
            except Exception as exc:
                last_err = exc
                if attempt < 2:
                    await asyncio.sleep(0.5 * (attempt + 1))

    raise RuntimeError(f"Failed to send VK message after retries: {last_err}")


async def exchange_oauth_code(code: str, redirect_uri: str) -> dict[str, Any]:
    token_url = getattr(settings, "oauth_token_url", "") or ""
    client_id = getattr(settings, "oauth_client_id", "") or ""
    client_secret = getattr(settings, "oauth_client_secret", "") or ""

    if not token_url or not client_id:
        return {
            "access_token": f"mock_token_{code}",
            "refresh_token": f"mock_refresh_{code}",
            "expires_in": 3600,
        }

    payload = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "client_secret": client_secret,
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(token_url, data=payload)
        resp.raise_for_status()
        return resp.json()


async def fetch_external_events(encrypted_token: str, since: datetime | None = None) -> list[dict[str, Any]]:
    calendar_url = getattr(settings, "calendar_api_url", "") or ""
    if not calendar_url:
        return []

    token = decrypt(encrypted_token)
    headers = {"Authorization": f"Bearer {token}"}
    params: dict[str, str] = {}
    if since is not None:
        params["updated_after"] = since.astimezone(timezone.utc).isoformat()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(calendar_url, headers=headers, params=params)
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list):
            return data
        return data.get("items", [])