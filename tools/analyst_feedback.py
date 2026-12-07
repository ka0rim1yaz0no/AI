"""Local operator correction queue. No web endpoint and no reads from chat history."""
import argparse
import getpass
import json
import os
import sqlite3
import sys
from pathlib import Path

KINDS = ("match", "currency", "missing-cost", "calculation", "intent", "freshness", "source", "classification")
METHODS = ("margin", "supplier", "validation", "demand", "comparable", "other")
DEFAULT_DB = Path(__file__).resolve().parents[1] / ".aissistly" / "feedback.sqlite3"


def connect(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS feedback (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, prompt TEXT NOT NULL,
        observed TEXT NOT NULL, correction TEXT NOT NULL, basis TEXT NOT NULL, method TEXT,
        author TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        status TEXT NOT NULL DEFAULT 'pending', reviewer TEXT, reviewed TEXT, note TEXT)""")
    return db


def record(db, sample, author):
    if not isinstance(sample, dict) or sample.get("kind") not in KINDS:
        raise ValueError("Select a supported correction kind.")
    method = sample.get("method")
    if method is not None and method not in METHODS:
        raise ValueError("An optional method must match a supervised selector label.")
    fields = []
    for key in ("prompt", "observed", "correction", "basis"):
        value = sample.get(key)
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 1500 or any(ord(c)<32 for c in value):
            raise ValueError(f"{key} must be a single nonempty line of at most 1500 characters.")
        fields.append(value.strip())
    with db:
        row = db.execute("""INSERT INTO feedback(kind,prompt,observed,correction,basis,method,author)
                            VALUES(?,?,?,?,?,?,?)""", (sample["kind"], *fields, method, author))
    return row.lastrowid


def review(db, row_id, decision, note, reviewer):
    if decision not in ("approved", "rejected") or not isinstance(note, str) or not 1 <= len(note.strip()) <= 1500:
        raise ValueError("Select a review outcome and provide a reason.")
    with db:
        changed = db.execute("""UPDATE feedback SET status=?, reviewer=?, reviewed=CURRENT_TIMESTAMP, note=?
                                WHERE id=? AND status='pending'""", (decision, reviewer, note.strip(), row_id))
        if changed.rowcount != 1:
            raise ValueError("No pending case with that ID. Reviewed cases retain their original decision.")


def approved_examples(db):
    """Exclude disputed labels until an operator curates a correction offline."""
    return db.execute("""SELECT MIN(method), prompt FROM feedback WHERE status='approved' AND method IS NOT NULL
                         GROUP BY prompt COLLATE NOCASE HAVING COUNT(DISTINCT method)=1 ORDER BY MIN(id)""")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="Record a de-identified, authorized correction from a local JSON file.")
    add.add_argument("file", type=Path)
    listing = sub.add_parser("list")
    listing.add_argument("--status", choices=("pending", "approved", "rejected"), default="pending")
    show = sub.add_parser("show")
    show.add_argument("id", type=int)
    audit = sub.add_parser("review")
    audit.add_argument("id", type=int)
    audit.add_argument("decision", choices=("approved", "rejected"))
    audit.add_argument("--note", required=True, help="Document the evidence and permission for any training use.")
    sub.add_parser("export", help="Print approved, unambiguous labeled prompts as UTF-8 TSV.")
    args = parser.parse_args()
    if os.name != "nt":
        os.umask(0o077)
    db = connect(args.db)
    try:
        if args.command == "add":
            print(record(db, json.loads(args.file.read_text(encoding="utf-8-sig")), getpass.getuser()))
        elif args.command == "review":
            review(db, args.id, args.decision, args.note, getpass.getuser())
        elif args.command == "show":
            data = db.execute("SELECT * FROM feedback WHERE id=?", (args.id,)).fetchone()
            if data is None:
                raise ValueError("Case not found.")
            print(json.dumps(dict(data), ensure_ascii=False, indent=2))
        elif args.command == "list":
            for data in db.execute("SELECT id,kind,created,author,status FROM feedback WHERE status=? ORDER BY id", (args.status,)):
                print(json.dumps(dict(data), ensure_ascii=False))
        else:
            sys.stdout.reconfigure(encoding="utf-8")
            for method, prompt in approved_examples(db):
                print(f"{method}\t{prompt}")
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.exit(1, f"{error}\n")
    finally:
        db.close()


if __name__ == "__main__":
    main()
