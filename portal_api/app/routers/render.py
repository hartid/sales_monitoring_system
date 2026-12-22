import base64
import os
import threading
from urllib.request import Request, urlopen

from fastapi import HTTPException, Response

slots = threading.BoundedSemaphore(2)


def snapshot(uid: str):
    if not slots.acquire(blocking=False):
        raise HTTPException(429, "Очередь Grafana занята")
    try:
        height = 1250 if os.getenv("LITE_MODE") and uid == "tech-system-health" else 3600
        url = os.environ["INTERNAL_GRAFANA"] + f"/render/d/{uid}/report?from=now-7d&to=now&width=1600&height={height}&kiosk"
        credentials = os.environ["SNAPSHOT_USER"] + ":" + os.environ["SNAPSHOT_PASSWORD"]
        token = base64.b64encode(credentials.encode()).decode()
        with urlopen(Request(url, headers={"Authorization": "Basic " + token}), timeout=50) as result:
            data = result.read(16 * 1024 * 1024)
        if not data.startswith(b"\x89PNG\r\n\x1a\n") or not data.endswith(b"IEND\xaeB`\x82"):
            raise ValueError()
        return Response(data, media_type="image/png", headers={"Cache-Control": "private, no-store"})
    except (OSError, KeyError, ValueError):
        raise HTTPException(503, "Снимок Grafana недоступен") from None
    finally:
        slots.release()
