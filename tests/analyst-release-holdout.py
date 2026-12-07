"""Second, independently locked test set using the original HTTP scorer."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path


HERE=Path(__file__).resolve().parent
CORE=HERE/"analyst-holdout.py"
spec=importlib.util.spec_from_file_location("locked_analyst_benchmark",CORE)
bench=importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)
bench.ART=HERE/"analyst-release-holdout"
bench.CASES=bench.ART/"cases.json"
bench.LOCK=bench.ART/"lock.json"
bench.MODEL_CROSSOVER=set()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--lock",action="store_true")
    parser.add_argument("--runtime",choices=("baseline","candidate"),default="baseline")
    parser.add_argument("--lane",choices=("controlled","model"),default="controlled")
    parser.add_argument("--label",default="original",choices=("original","release","reproduction","release-recheck"))
    parser.add_argument("--model",default="gemma3:4b")
    args=parser.parse_args()
    checksum=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    if args.lock:
        bench.lock_inputs()
        meta=json.loads(bench.LOCK.read_text(encoding="utf-8"))
        meta["releaseRunnerSha256"]=checksum
        meta["acceptance"]="Compare full-case and individual criterion scores to the original deployment. Separately disclose each material wrong answer or new domain-routing regression. An improvement in average scoring cannot cancel a safety regression."
        bench.LOCK.write_text(json.dumps(meta,indent=2)+"\n",encoding="utf-8")
        return
    if json.loads(bench.LOCK.read_text(encoding="utf-8"))["releaseRunnerSha256"]!=checksum:
        raise SystemExit("Locked release wrapper changed.")
    bench.run(args)


if __name__=="__main__":
    main()
