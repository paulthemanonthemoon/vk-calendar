import asyncio
import httpx
from sqlalchemy.orm import Session
from app.config import settings
from app.models import ErrorLog


async def send_vk(vk_user_id: int, text: str, db: Session | None = None) -> int:
    url = "https://api.vk.com/method/messages.send"
    data = {
        "user_id": vk_user_id,
        "random_id": int(asyncio.get_running_loop().time() * 1000) % (2**31 - 1),
        "message": text,
        "access_token": settings.vk_token,
        "v": settings.vk_api_version,
    }
    err: Exception | None = None
    for i in range(3):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.post(url, data=data)
                r.raise_for_status()
                body = r.json()
                if "error" in body:
                    raise RuntimeError(body["error"].get("error_msg", "vk error"))
                return int(body["response"])
        except Exception as e:
            err = e
            if i < 2:
                await asyncio.sleep(0.5 * (2**i))
    if db is not None:
        db.add(ErrorLog(code="VK_SEND_ERROR", message=str(err), context={"vk_user_id": vk_user_id}))
        db.commit()
    raise RuntimeError(str(err))