"""Run inside portal-api. Resolve dashboard variables and compare actual panel queries."""
import os
import sys
import time
from decimal import Decimal

import httpx

client = httpx.Client(base_url=os.environ["INTERNAL_GRAFANA"], timeout=30,
                      auth=(os.environ["SNAPSHOT_USER"], os.environ["SNAPSHOT_PASSWORD"]))
dashboard = client.get("/api/dashboards/uid/sales-overview").raise_for_status().json()["dashboard"]
end = int(time.time() * 1000)


def query(target):
    response = client.post("/api/ds/query", json={"queries": [target],
                           "from": str(end - 604800000), "to": str(end)})
    if response.is_error:
        print("Grafana data query failed", response.status_code, response.text[:350])
    result = response.raise_for_status().json()["results"][target["refId"]]
    assert not result.get("error"), result["error"]
    return result["frames"][0]["data"]["values"][0]


panels = {panel["title"]: panel for panel in dashboard["panels"]}
revenue = panels["Выручка (нетто)"]["targets"][0]
variables = {}
for var in dashboard["templating"]["list"]:
    values = query({**revenue, "rawSql": var["query"]})
    assert values
    variables["$" + var["name"]] = ",".join("'" + str(v).replace("'", "''") + "'" for v in values)
for title, expected in zip(["Выручка (нетто)", "Заказы (оплаченные)"], sys.argv[1:], strict=True):
    target = panels[title]["targets"][0]
    for key, value in variables.items():
        target["rawSql"] = target["rawSql"].replace(key, value)
    number = Decimal(str(query(target)[0]))
    assert number == Decimal(expected), (title, number, expected)
    print("Verified Grafana panel", title, number)
