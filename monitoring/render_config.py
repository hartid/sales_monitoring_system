"""Подставляет ${VAR} из окружения в шаблоны *.tmpl (Prometheus и Alertmanager не читают env сами).
Строго: если переменной нет - ошибка и ненулевой код выхода (compose не запустит зависимые сервисы)."""
import os
import re
import sys
from pathlib import Path

SRC, DST = Path("/templates"), Path("/out")
missing: set[str] = set()


def sub(m: re.Match) -> str:
    name = m.group(1)
    if name not in os.environ:
        missing.add(name)
        return m.group(0)
    return os.environ[name]


for tmpl in sorted(SRC.glob("*.tmpl")):
    text = re.sub(r"\$\{([A-Z0-9_]+)\}", sub, tmpl.read_text())
    (DST / tmpl.name[:-5]).write_text(text)
    print("rendered", tmpl.name)
if missing:
    sys.exit(f"Variables are not set (define them in .env): {sorted(missing)}")
