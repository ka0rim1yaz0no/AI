"""Fit and calibrate a supervised bilingual classifier. No downloaded weights or private chats."""
import argparse
import hashlib
import json
import math
import os
import sys
from collections import Counter
from pathlib import Path

os.environ["OPENBLAS_NUM_THREADS"]="1"
os.environ["OMP_NUM_THREADS"]="1"
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"server"))
from analyst_model import classify, features

LABELS=["margin","supplier","validation","demand","comparable","other"]


def examples(path):
    data=[line.split("\t",1) for line in path.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]
    if any(len(x)!=2 or x[0] not in LABELS for x in data):
        raise ValueError(f"Invalid training record in {path.name}")
    if len({p.casefold() for _,p in data})!=len(data):
        raise ValueError(f"Duplicate question in {path.name}")
    return data


def dataset_hash(path):
    # universal newlines keep the provenance hash reproducible after Windows/Linux checkouts.
    return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def fit(data):
    samples=[features(prompt) for _,prompt in data]
    dfs=Counter(k for sample in samples for k in sample)
    keys=sorted(k for k,n in dfs.items() if n>=2)
    index={k:i for i,k in enumerate(keys)}
    idf=np.array([1+math.log((len(data)+1)/(dfs[k]+1))*.40 for k in keys],dtype=np.float64)
    x=np.zeros((len(data),len(keys)))
    for r,ft in enumerate(samples):
        for key,n in ft.items():
            if key in index:
                j=index[key]
                x[r,j]=n*idf[j]
    x/=np.maximum(np.linalg.norm(x,axis=1,keepdims=True),1e-9)
    y=np.array([LABELS.index(c) for c,_ in data])
    targets=np.eye(len(LABELS))[y]
    # Confusing two different analysis methods costs more than requesting further details.
    sample_weight=len(y)/(len(LABELS)*np.bincount(y)[y])
    design=np.column_stack((np.ones(len(x)),x))
    w=np.zeros((design.shape[1],len(LABELS)))
    m=np.zeros_like(w)
    v=np.zeros_like(w)
    for step in range(1,211):
        logit=design@w
        exp=np.exp(logit-logit.max(axis=1,keepdims=True))
        grad=design.T@((exp/exp.sum(axis=1,keepdims=True)-targets)*sample_weight[:,None])/len(y)
        grad[1:]+=.00006*w[1:]
        m=.9*m+.1*grad
        v=.999*v+.001*grad**2
        w-=.065*(m/(1-.9**step))/(np.sqrt(v/(1-.999**step))+1e-9)
    return {"version":"2026-12-08.1","architecture":"TF-IDF word and character features, multinomial logistic regression",
            "labels":LABELS,"threshold":.60,"minLead":.20,"bias":np.round(w[0],5).tolist(),
            "features":{k:[round(float(idf[i]),5),*np.round(w[i+1],5).tolist()] for i,k in enumerate(keys)}}


def assess(data,model):
    counts=Counter()
    for expected,prompt in data:
        guess=classify(prompt,model)
        if guess:
            counts["correct" if guess==expected else "wrong"]+=1
        else:
            counts["correctFallback" if expected=="other" else "missed"]+=1
    return {k:counts[k] for k in ("correct","wrong","correctFallback","missed")}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Fit an offline analyst candidate for evaluation.")
    parser.add_argument("--output", type=Path, default=ROOT/".aissistly"/"analyst-candidate.json")
    args=parser.parse_args()
    if args.output.resolve()==(ROOT/"server"/"AISSISTLY_Analyst_Model.json").resolve():
        parser.error("Write a separate candidate, evaluate it, then explicitly promote the evaluated file.")
    train_path=Path(__file__).with_name("analyst-training.tsv")
    dev_path=Path(__file__).with_name("analyst-calibration.tsv")
    train,dev=examples(train_path),examples(dev_path)
    if {p.casefold() for _,p in train} & {p.casefold() for _,p in dev}:
        raise ValueError("Calibration prompts overlap the training data")
    model=fit(train)
    choices=[]
    for cutoff in (.52,.58,.64,.70,.76,.82,.88,.94):
        model["threshold"]=cutoff
        stats=assess(dev,model)
        choices.append((stats["wrong"],-stats["correct"],cutoff))
    _,_,model["threshold"]=min(choices)
    model["training"]={"trainingRows":len(train),"developmentRows":len(dev),"examplesPerClass":dict(Counter(k for k,_ in train)),
                       "trainingSHA256":dataset_hash(train_path),"developmentSHA256":dataset_hash(dev_path),
                       "hashFormat":"UTF-8 with LF newlines",
                       "development":assess(dev,model),"fit":assess(train,model),"optimizer":"full-batch Adam, 210 steps"}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(model,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    print(json.dumps({"features":len(model["features"]),"threshold":model["threshold"],**model["training"]},ensure_ascii=False))
