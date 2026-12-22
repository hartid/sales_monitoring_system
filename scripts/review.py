"""Local self-review records. No remote credentials or GitHub approvals."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def check_refs(lines, head):
    for line in lines:
        _, sha, remote, _ = line.split()
        if remote == "refs/heads/main" or not remote.startswith("refs/heads/"):
            raise ValueError("Push a working branch and use a pull request")
        if sha != head:
            raise ValueError("Review and push the checked-out commit only")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["record", "verify", "verify-push"])
    parser.add_argument("--reviewer", default="")
    parser.add_argument("--summary", default="")
    args = parser.parse_args()
    head = git("rev-parse", "HEAD")
    if git("status", "--porcelain"):
        sys.exit("Review requires a clean working tree")
    path = Path(git("rev-parse", "--git-path", "sales-reviews")) / f"{head}.json"
    if args.command == "record":
        if not args.reviewer.strip() or not args.summary.strip():
            parser.error("Provide --reviewer and --summary")
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(dict(sha=head, reviewer=args.reviewer, summary=args.summary,
                                        timestamp=datetime.now(timezone.utc).isoformat())), encoding="utf-8")
    if args.command == "verify-push":
        try:
            check_refs(sys.stdin, head)
        except ValueError as exc:
            sys.exit(str(exc))
    if not path.exists():
        sys.exit("Review missing for " + head)
    record = json.loads(path.read_text(encoding="utf-8"))
    if record.get("sha") != head or not all(record.get(k, "").strip() for k in ("reviewer", "summary")):
        sys.exit("Invalid review record")
    print("Reviewed", head)


if __name__ == "__main__":
    main()
