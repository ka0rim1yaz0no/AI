"""Validate an upload before exposing it through the live nginx site."""
import ast
import hashlib
import json
import sys
import tarfile
from pathlib import Path, PurePosixPath


def verify(archive, manifest):
    expected = json.loads(Path(manifest).read_text(encoding="utf-8-sig"))
    catalog = "server/AISSISTLY_Trade_Reference_Sources.json"
    supplied_digest = "4abdc65af029375051155120ed8b0e9d96beff5e2d716272079bb28fa7a9c82d"
    if expected.get(catalog) != supplied_digest or "dist/index.html" not in expected:
        raise ValueError("The manifest lacks the supplied source directory or frontend")
    seen = set()
    with tarfile.open(archive, "r:gz") as package:
        for entry in package:
            name = entry.name
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"Unexpected archive path {name}")
            if entry.isdir():
                continue
            if not entry.isfile() or name not in expected or name in seen:
                raise ValueError(f"Unexpected archive member {name}")
            with package.extractfile(entry) as source:
                contents = source.read()
            if hashlib.sha256(contents).hexdigest() != expected[name]:
                raise ValueError(f"Digest mismatch for {name}")
            if name.endswith(".py"):
                ast.parse(contents, filename=name)
            if name == catalog and len(json.loads(contents)["sources"]) != 37:
                raise ValueError("The supplied source directory must contain its 37 records")
            seen.add(name)
    if seen != set(expected):
        raise ValueError("Archive is missing " + ", ".join(sorted(set(expected) - seen)))
    print(f"Verified {len(seen)} release files and the original 37-record directory ({supplied_digest}).")


if __name__ == "__main__":
    verify(*sys.argv[1:])
