"""Run against an isolated test portal only."""
import concurrent.futures
import json
import os
import time
from pathlib import Path

import httpx


def measure(url, token, workers=10, iterations=30):
    paths = ["auth/me", "dashboards", "analytics/overview", "analytics/shops", "analytics/sellers"]
    with httpx.Client(base_url=url + "/api/", headers={"Authorization": "Bearer " + token},
                      timeout=10, trust_env=False) as client:
        def request(index):
            start = time.perf_counter()
            try:
                response = client.get(paths[index % len(paths)])
                ok = response.status_code == 200 and isinstance(response.json(), (list, dict))
            except (httpx.HTTPError, ValueError):
                ok = False
            return ok, 1000 * (time.perf_counter() - start)

        start = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(workers) as executor:
            results = list(executor.map(request, range(workers * iterations)))
        elapsed = time.perf_counter() - start
    times = sorted(t for _, t in results)
    report = dict(workers=workers, requests=len(times), errors=sum(not ok for ok, _ in results),
                  rps=round(len(times) / elapsed, 2),
                  **{f"p{p}_ms": round(times[(len(times)*p-1)//100], 2) for p in (50, 95, 99)})
    print(json.dumps(report))
    Path(os.getenv("LOAD_REPORT", "load-result.json")).write_text(json.dumps(report, indent=2))
    if report["errors"] or report["p95_ms"] > float(os.getenv("P95_MS", "2000")):
        raise RuntimeError("Load criteria not met")


if __name__ == "__main__":
    measure(os.environ["QA_URL"], os.environ["QA_TOKEN"],
            int(os.getenv("WORKERS", "10")), int(os.getenv("ITERATIONS", "30")))
