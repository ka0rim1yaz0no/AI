"""Supplemental acceptance on supplier, fee and pack inputs, relative to frozen .2."""
import argparse
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent
spec=spec_from_file_location("original_scorer", HERE/"analyst-holdout.py")
bench=module_from_spec(spec)
spec.loader.exec_module(bench)
bench.ART=HERE/"analyst-focused-holdout"
bench.CASES=bench.ART/"cases.json"
bench.LOCK=bench.ART/"lock.json"
bench.BASE=HERE/"analyst-release-holdout"/"20261207.2-runtime.zip"


def main():
    args=argparse.ArgumentParser()
    args.add_argument("--lock",action="store_true")
    args.add_argument("--runtime",choices=("baseline","candidate"),default="baseline")
    args.add_argument("--label",choices=("before","after","reproduction"),default="before")
    args=args.parse_args()
    path=Path(__file__).resolve()
    if args.lock:
        if bench.LOCK.exists():
            raise SystemExit("Lock already exists.")
        lock={"lockedAt":bench.iso(),"baseline":"2026-12-07.2 archived runtime",
              "casesSha256":bench.digest(bench.CASES),"runnerSha256":bench.digest(HERE/"analyst-holdout.py"),
              "baselineArchiveSha256":bench.digest(bench.BASE),"wrapperSha256":bench.digest(path)}
        bench.LOCK.write_text(json.dumps(lock,indent=2)+"\n",encoding="utf-8")
        return
    if json.loads(bench.LOCK.read_text(encoding="utf-8"))["wrapperSha256"]!=bench.digest(path):
        raise SystemExit("The benchmark wrapper changed.")
    args.lane="controlled"
    args.model="gemma3:4b"
    bench.run(args)


if __name__=="__main__":
    main()
