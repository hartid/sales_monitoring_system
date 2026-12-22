import time
from app.routers.render import snapshot
from fastapi import HTTPException

for i in range(6):
    try:
        data = snapshot("tech-system-health")
        print("Grafana PNG OK", len(data.body))
        break
    except HTTPException as error:
        print("Grafana", error.status_code, flush=True)
        time.sleep(5)
else:
    raise SystemExit(1)
