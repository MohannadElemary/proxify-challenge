#!/usr/bin/env python3
"""Inspect Accord's memory from a terminal in the project. No Claude session needed."""
import argparse
import sys

from ledger import display, refresh, status, transaction
from project import project_root, storage_dir


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default=".", help="project or a subdirectory (default: here)")
    parser.add_argument("--all", action="store_true", help="include stale and retired notes")
    parser.add_argument("--location", action="store_true", help="print the local ledger path")
    args = parser.parse_args()
    root = project_root(args.project)
    path = storage_dir(root) / "memory.json"
    if args.location:
        print(path)
        return
    if not path.exists():
        print("No matching decisions.")
        return
    with transaction(root) as state:
        refresh(root, state)
        shown = 0
        for rule in state["rules"]:
            life = status(root, rule)
            if args.all or life == "active":
                print(f"{life.upper()} {display(rule)}")
                if rule.get("until"):
                    print(f'  Until {rule["until"]["kind"]} {rule["until"]["value"]}')
                if rule.get("guard"):
                    print(f'  Guard: {rule["guard"]}, attempts: {rule["attempts"]}')
                shown += 1
        if not shown:
            print("No matching decisions.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError):
        print("Accord could not read this project's ledger.", file=sys.stderr)
        sys.exit(1)
