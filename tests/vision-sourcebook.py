"""Compare actual local OCR with two public labels. Downloads small samples on demand."""
import base64
import difflib
import io
import json
import os
import re
import sqlite3
import sys
import tarfile
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.request import Request, urlopen

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"server"))
from product_grounding import receipt_engine, receipt_response


def get(url, byte_range=None, limit=4_000_000):
    req=Request(url,headers={"Range":byte_range} if byte_range else {})
    with urlopen(req,timeout=40) as res:
        if byte_range and (res.status!=206 or not res.headers.get("Content-Range","").startswith("bytes "+byte_range[6:].split("-")[0]+"-")):
            raise ValueError("Source did not serve the requested range")
        data=res.read(limit+1)
        if len(data)>limit:
            raise ValueError("Sample is larger than the selected evaluation limit")
        return data


def nvidia():
    repo="nvidia/Llama-Nemotron-VLM-Dataset-v1"
    revision=json.loads(get("https://huggingface.co/api/datasets/"+repo))["sha"]
    base=f"https://huggingface.co/datasets/{repo}/resolve/{revision}/"
    record=json.loads(get(base+"ocr_2.jsonl","bytes=0-8191").splitlines()[0])
    key,extension=record["image"].rsplit(".",1)
    with tempfile.TemporaryDirectory() as temp:
        index=Path(temp)/"index.sqlite"
        index.write_bytes(get(base+"ocr_2_images/.nv-meta/index.sqlite"))
        with closing(sqlite3.connect(index.as_uri()+"?mode=ro",uri=True)) as db:
            shard,offset,size=db.execute("SELECT tar_file_id,byte_offset,byte_size FROM samples WHERE sample_key=?",(key,)).fetchone()
    chunk=get(base+f"ocr_2_images/shard_{shard:06d}.tar",f"bytes={offset}-{offset+size-1}")
    with tarfile.open(fileobj=io.BytesIO(chunk),mode="r:") as tar:
        item=next(member for member in tar if Path(member.name).name==record["image"])
        img=tar.extractfile(item).read()
    ref=next(msg["value"] for msg in record["conversations"] if msg["from"]=="gpt")
    return f"NVIDIA ocr_2, {record['id']}, revision {revision}",img,ref


def cord():
    dataset="naver-clova-ix/cord-v2"
    data=json.loads(get("https://datasets-server.huggingface.co/rows?dataset=naver-clova-ix%2Fcord-v2&config=default&split=test&offset=0&length=1"))
    row=data["rows"][0]["row"]
    gt=json.loads(row["ground_truth"])
    reference=" ".join(word["text"] for line in gt["valid_line"] for word in line["words"])
    return dataset+", test row 0",get(row["image"]["src"]),reference


def run(source):
    name,raw,ref=source()
    mime="png" if raw.startswith(b"\x89PNG") else "jpeg" if raw.startswith(b"\xff\xd8") else "webp"
    image="data:image/"+mime+";base64,"+base64.b64encode(raw).decode("ascii")
    response=receipt_response({"query":"Transcribe the visible text in this document.","image":image,"direction":"CN_US"})
    rows=response["sections"][0]["items"]
    actual=" ".join(r["value"] for r in rows)
    clean=lambda s:re.sub(r"\s+","",s.casefold())
    expected,observed=clean(ref),clean(actual)
    numbers=lambda s:set(re.findall(r"(?<!\w)\d+(?:[.,]\d+)*(?!\w)",s))
    wanted,seen=numbers(ref),numbers(actual)
    assert not response["economicInputs"]
    print(json.dumps({"source":name,"method":response.get("transcriptionMethod","Local vision model transcription"),
          "engine":"Tesseract" if receipt_engine() else os.getenv("AISSISTLY_VISION_MODEL","gemma3:4b"),
          "referenceCharacters":len(expected),"transcribedCharacters":len(observed),
          "exactNormalizedMatch":expected==observed,"characterSequenceSimilarity":round(difflib.SequenceMatcher(None,expected,observed,autojunk=False).ratio(),3),
          "referenceNumericTokens":len(wanted),"matchedNumericTokens":len(seen&wanted),"extraNumericTokens":len(seen-wanted),
          "costInputsFromOCR":len(response["economicInputs"])},ensure_ascii=True),flush=True)


if __name__=="__main__":
    for provider in (cord,nvidia):
        run(provider)
