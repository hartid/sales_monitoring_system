"""docker-exporter: метрики контейнеров docker compose через Docker Engine API (/var/run/docker.sock).

Заменяет cAdvisor: работает одинаково в Linux, Docker Desktop и WSL2, а имя сервиса берётся из метки
com.docker.compose.service, поэтому каждая метрика получает лейбл `service`.
Счётчики (CPU, сеть, диск) отдаются накопленными значениями - rate() считает Prometheus.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import httpx
from prometheus_client import REGISTRY, start_http_server
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("docker-exporter")

def _req(name: str) -> str:
    try:
        return os.environ[name]
    except KeyError:
        raise RuntimeError(f"Environment variable {name} is not set (define it in .env)") from None


SOCKET = _req("DOCKER_SOCKET")
PROJECT = _req("COMPOSE_PROJECT")                 # пусто = все compose-проекты
PORT = int(_req("PORT"))
SERVICE_LABEL = "com.docker.compose.service"
PROJECT_LABEL = "com.docker.compose.project"


def parse_time(s: str) -> float:
    """'2026-12-20T14:00:00.123456789Z' -> epoch (Docker отдаёт наносекунды, datetime умеет микросекунды)."""
    s = re.sub(r"(\.\d{6})\d+", r"\1", s.replace("Z", "+00:00"))
    return datetime.fromisoformat(s).timestamp()


def parse_stats(st: dict) -> dict:
    mem = st.get("memory_stats") or {}
    mstats = mem.get("stats") or {}
    cache = mstats.get("inactive_file", mstats.get("total_inactive_file", 0))   # cgroup v2 / v1
    nets = st.get("networks") or {}
    blk = (st.get("blkio_stats") or {}).get("io_service_bytes_recursive") or []
    return {
        "cpu_seconds": ((st.get("cpu_stats") or {}).get("cpu_usage") or {}).get("total_usage", 0) / 1e9,
        "mem_working_set": max(0, mem.get("usage", 0) - cache),
        "net_rx": sum(n.get("rx_bytes", 0) for n in nets.values()),
        "net_tx": sum(n.get("tx_bytes", 0) for n in nets.values()),
        "fs_read": sum(e.get("value", 0) for e in blk if str(e.get("op", "")).lower() == "read"),
        "fs_write": sum(e.get("value", 0) for e in blk if str(e.get("op", "")).lower() == "write"),
    }


class DockerCollector:
    def __init__(self, transport: httpx.BaseTransport | None = None):
        self.http = httpx.Client(transport=transport or httpx.HTTPTransport(uds=SOCKET),
                                 base_url="http://docker", timeout=10)
        self.pool = ThreadPoolExecutor(max_workers=8)

    def _containers(self) -> list[dict]:
        label = f"{PROJECT_LABEL}={PROJECT}" if PROJECT else PROJECT_LABEL
        r = self.http.get("/containers/json", params={"all": "true", "filters": json.dumps({"label": [label]})})
        r.raise_for_status()
        return r.json()

    def _details(self, c: dict) -> dict | None:
        try:
            info = self.http.get(f"/containers/{c['Id']}/json").json()
            stats = self.http.get(f"/containers/{c['Id']}/stats", params={"stream": "false", "one-shot": "true"}).json()
            return {**parse_stats(stats), "started": parse_time(info["State"]["StartedAt"]),
                    "restarts": info.get("RestartCount", 0)}
        except Exception:  # noqa: BLE001
            log.exception("stats for %s failed", c.get("Names"))
            return None

    def collect(self):
        up = GaugeMetricFamily("docker_exporter_up", "1, если Docker API доступен")
        t0 = time.perf_counter()
        try:
            containers = self._containers()
        except Exception:  # noqa: BLE001
            log.exception("docker api unavailable")
            up.add_metric([], 0)
            yield up
            return
        up.add_metric([], 1)

        L = ["service", "container"]
        fam = {
            "cpu": CounterMetricFamily("docker_container_cpu_usage_seconds", "CPU-время контейнера", labels=L),
            "mem": GaugeMetricFamily("docker_container_memory_working_set_bytes", "Память: usage минус inactive_file", labels=L),
            "rx": CounterMetricFamily("docker_container_network_receive_bytes", "Принято по сети", labels=L),
            "tx": CounterMetricFamily("docker_container_network_transmit_bytes", "Передано по сети", labels=L),
            "rd": CounterMetricFamily("docker_container_fs_read_bytes", "Прочитано с диска", labels=L),
            "wr": CounterMetricFamily("docker_container_fs_write_bytes", "Записано на диск", labels=L),
            "start": GaugeMetricFamily("docker_container_start_time_seconds", "Время последнего старта контейнера", labels=L),
            "restarts": GaugeMetricFamily("docker_container_restart_count", "RestartCount (политика перезапуска)", labels=L),
            "running": GaugeMetricFamily("docker_container_running", "1, если контейнер запущен", labels=L),
        }
        running = [c for c in containers if c.get("State") == "running"]
        details = dict(zip((c["Id"] for c in running), self.pool.map(self._details, running)))
        for c in containers:
            lab = [c["Labels"].get(SERVICE_LABEL, "unknown"), c["Names"][0].lstrip("/")]
            fam["running"].add_metric(lab, 1.0 if c.get("State") == "running" else 0.0)
            d = details.get(c["Id"])
            if not d:
                continue
            fam["cpu"].add_metric(lab, d["cpu_seconds"])
            fam["mem"].add_metric(lab, d["mem_working_set"])
            fam["rx"].add_metric(lab, d["net_rx"])
            fam["tx"].add_metric(lab, d["net_tx"])
            fam["rd"].add_metric(lab, d["fs_read"])
            fam["wr"].add_metric(lab, d["fs_write"])
            fam["start"].add_metric(lab, d["started"])
            fam["restarts"].add_metric(lab, d["restarts"])
        yield up
        yield from fam.values()
        dur = GaugeMetricFamily("docker_exporter_scrape_duration_seconds", "Время сбора метрик")
        dur.add_metric([], time.perf_counter() - t0)
        yield dur


if __name__ == "__main__":
    REGISTRY.register(DockerCollector())
    start_http_server(PORT)
    log.info("docker-exporter on :%s (socket %s)", PORT, SOCKET)
    while True:
        time.sleep(3600)
