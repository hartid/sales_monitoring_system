"""Run repository checks and write an evidence bundle for this run."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]


def errors(root, paths):
    for name in paths:
        path = root / name
        if not path.is_file():
            continue
        if (path.name.startswith(".env") and path.name != ".env.example") or path.suffix in {".pem", ".key"}:
            yield f"Secret filename: {name}"
        if path.suffix == ".md":
            for link in re.findall(r"\[[^\]]*\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
                target = urlsplit(link.strip("<>"))
                if not target.scheme and target.path:
                    dest = (path.parent / unquote(target.path)).resolve()
                    if not dest.is_relative_to(root) or not dest.exists():
                        yield f"{name}: {link}"


def summary(xml, coverage, load):
    cases = ElementTree.parse(xml).findall(".//testcase")
    counts = {}
    failed = []
    for case in cases:
        group = case.get("classname", "").split(".")[-1]
        row = counts.setdefault(group, [0, 0, 0])
        outcome = 2 if any(case.find(k) is not None for k in ("failure", "error")) else int(case.find("skipped") is not None)
        row[outcome] += 1
        if outcome:
            failed.append(f"- {group} / {case.get('name')} — " + ("ошибка" if outcome == 2 else "пропуск"))
    lines = ["# Протокол pytest", "", "| Набор | Успех | Пропуск | Ошибка |", "|---|---:|---:|---:|"]
    for group, row in sorted(counts.items()):
        lines.append(f"| {group} | {row[0]} | {row[1]} | {row[2]} |")
    lines += ["", *failed]
    if coverage.exists():
        rate = float(ElementTree.parse(coverage).getroot().get("line-rate"))
        lines.append(f"\nПокрытие строк измеряемых модулей Python — {rate:.1%}.")
    if load.exists():
        data = json.loads(load.read_text())
        lines += ["", "## Нагрузка на портал с тестовым ClickHouse", "",
                  "| Потоки | Запросы | Ошибки | RPS | p50, мс | p95, мс | p99, мс |",
                  "|---|---|---|---|---|---|---|",
                  "| " + " | ".join(str(data[k]) for k in ("workers", "requests", "errors", "rps", "p50_ms", "p95_ms", "p99_ms")) + " |"]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--load", action="store_true")
    args = parser.parse_args()
    os.chdir(ROOT)
    paths = subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")
    issues = list(errors(ROOT, paths))
    if issues:
        sys.exit("\n".join(issues))
    for cmd in (["git", "diff", "--check"], ["git", "diff", "--cached", "--check"],
                ["node", "--check", "portal_api/app/web/app.js"]):
        subprocess.run(cmd, check=True)
    dsn = os.getenv("TEST_PG_DSN", "")
    if dsn and not urlsplit(dsn).path.endswith(("_qa", "_test")):
        sys.exit("Use a disposable database ending in _qa or _test. Fixtures truncate tables.")
    if args.load and not dsn:
        sys.exit("Set TEST_PG_DSN to an isolated test database")
    out = Path("reports")
    out.mkdir(exist_ok=True)
    xml, cov, load = (out / n for n in ("tests.xml", "coverage.xml", "load.json"))
    for artifact in (xml, cov, load, out / "summary.md"):
        artifact.unlink(missing_ok=True)
    os.environ.update(RUN_LOAD=str(int(args.load)), LOAD_REPORT=str(load))
    cmd = [sys.executable, "-m", "pytest", "tests", "-q", "-ra", "--tb=short", f"--junitxml={xml}",
           "--cov=portal_api/app", "--cov=ingest_api/app", "--cov=streaming_service/app",
           "--cov=shop_emulator/emulator", f"--cov-report=xml:{cov}", "--cov-report=term"]
    result = subprocess.run(cmd)
    if xml.exists():
        report = summary(xml, cov, load)
        (out / "summary.md").write_text(report, encoding="utf-8")
        print(report)
    if args.load and not load.exists():
        sys.exit("Load scenario did not finish")
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
