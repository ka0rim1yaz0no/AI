"""SQLite-backed, owner-scoped conversations and durable research turns."""
import hashlib
import json
import re
import secrets
from datetime import datetime, timezone


RECENT_TURNS = 6
MAX_CHAT_TURNS = 80
MEMORY_TURNS = 4
MEMORY_CHARS = 420
RECALL = re.compile(r"\b(?:earlier|previous(?:ly)?|original(?:ly)?|before|first (?:ask|say|mention)|remember|recap|summari[sz]e (?:this|our) chat)\b|之前|前面|先前|还记得|回顾", re.I)
PRODUCT_REFERENCE = re.compile(r"\b(?:it|this|that|them|the (?:one|item|product|model|order)|we (?:chose|picked|selected)|same|earlier|previous)\b|这款|那款|之前|之前选|先前|前面", re.I)
PRODUCT_TOPIC = re.compile(r"\b(?:products?|items?|models?|sku|profit|margin|costs?|price|shipping|delivery|freight|dut(?:y|ies)|tax(?:es)?|charges|supplier)\b|商品|产品|型号|利润|成本|价格|运费|关税|供应商", re.I)
COMMERCE_TOPIC = re.compile(r"\b(?:import|export|landed costs?|profit margin|shipping rate|tariffs?|market trends?|wholesale|supplier|products? to (?:buy|sell|import))\b|进口|出口|关税|到岸成本|供应商|利润率", re.I)
RESET_TOPIC = re.compile(r"\b(?:another|different|new|unrelated|separate) (?:product|item|sku|scenario|order)\b|换(?:一款|个商品|个产品)|另(?:一款|一个)(?:商品|产品|订单)|新(?:的)?(?:商品|产品|方案)", re.I)
COMMON_WORDS = frozenset("about also and are can choose chose could did does earlier first from had have how item latest like may much one our over please previous price product question remember same should some tell than that the their them then there these they this those was were what when where which who why will with would you your".split())


class Problem(Exception):
    def __init__(self, code, message, *, retry_after=None):
        self.code = code
        self.retry_after = retry_after
        super().__init__(message)


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def pack(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def ident(value, name):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value):
        raise Problem(400, f"Invalid {name}.")
    return value


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS chats (
          owner TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL,
          direction TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL,
          parent_report TEXT, PRIMARY KEY(owner,id)
        );
        CREATE INDEX IF NOT EXISTS chats_recent ON chats(owner,updated DESC);
        CREATE TABLE IF NOT EXISTS chat_turns (
          owner TEXT NOT NULL, chat TEXT NOT NULL, id TEXT NOT NULL, job TEXT NOT NULL UNIQUE,
          seq INTEGER NOT NULL, direction TEXT NOT NULL, status TEXT NOT NULL, phase TEXT,
          fingerprint TEXT NOT NULL, request TEXT NOT NULL, result TEXT, error TEXT,
          created TEXT NOT NULL, updated TEXT NOT NULL, started TEXT, finished TEXT, snapshot TEXT,
          stored_bytes INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY(owner,chat,id), UNIQUE(owner,chat,seq)
        );
        CREATE INDEX IF NOT EXISTS chat_pending ON chat_turns(status);
        CREATE TABLE IF NOT EXISTS deleted_chat_ids (fingerprint TEXT PRIMARY KEY) WITHOUT ROWID;
    """)


def recover(db):
    db.execute("UPDATE chat_turns SET status='queued',phase=NULL,started=NULL WHERE status='running'")
    return db.execute("SELECT owner,chat,id,job FROM chat_turns WHERE status='queued' ORDER BY created,seq").fetchall()


def required_chat(db, owner, chat_id):
    row = db.execute("SELECT * FROM chats WHERE owner=? AND id=?", (owner, chat_id)).fetchone()
    if row is None:
        raise Problem(404, "This chat is unavailable in this workspace.")
    return row


def chat_fingerprint(owner,chat):
    return hashlib.sha256((owner+"\0"+chat).encode()).hexdigest()


def summary(row):
    return {"id": row["id"], "title": row["title"], "direction": row["direction"],
            "createdAt": row["created"], "updatedAt": row["updated"],
            "turnCount": row["turnCount"], "status": row["status"]}


OVERVIEW = """SELECT c.*,
    (SELECT COUNT(*) FROM chat_turns t WHERE t.owner=c.owner AND t.chat=c.id) AS turnCount,
    (SELECT status FROM chat_turns t WHERE t.owner=c.owner AND t.chat=c.id ORDER BY seq DESC LIMIT 1) AS status
    FROM chats c WHERE c.owner=?"""


def list_chats(db, owner):
    rows = db.execute(OVERVIEW + " ORDER BY updated DESC, rowid DESC", (owner,))
    return {"chats": [summary(row) for row in rows]}


def turn_view(row):
    request = json.loads(row["request"])
    name = request.pop("attachmentName", "")
    display = request.pop("displayQuery", request["query"])
    attachment = {"name": name} if name else None
    return {"id": row["id"], "jobId": row["job"], "direction": row["direction"], "query": display,
            "request": request, "attachment": attachment, "status": row["status"], "phase": row["phase"],
            "result": json.loads(row["result"]) if row["result"] else None,
            "error": row["error"], "snapshotId": row["snapshot"], "createdAt": row["created"],
            "updatedAt": row["updated"], "startedAt": row["started"], "finishedAt": row["finished"]}


def detail(db, owner, chat_id):
    row = db.execute(OVERVIEW + " AND c.id=?", (owner, chat_id)).fetchone()
    if row is None:
        raise Problem(404, "This chat is unavailable in this workspace.")
    turns = db.execute("SELECT * FROM chat_turns WHERE owner=? AND chat=? ORDER BY seq", (owner, chat_id))
    return {**summary(row), "turns": [turn_view(row) for row in turns]}


def job_view(row):
    result = {"id": row["job"], "chatId": row["chat"], "turnId": row["id"], "status": row["status"],
              "phase": row["phase"], "createdAt": row["created"], "startedAt": row["started"], "finishedAt": row["finished"]}
    if row["error"]:
        result["error"] = row["error"]
    if row["result"]:
        result["result"] = json.loads(row["result"])
    return result


def job(db, owner, job_id):
    row = db.execute("""SELECT job,chat,id,status,phase,created,started,finished,error,result
                       FROM chat_turns WHERE owner=? AND job=?""", (owner, job_id)).fetchone()
    return job_view(row) if row else None


def create_turn(db, owner, data, payload, capacity):
    """Create and enqueue a turn in one transaction; duplicate requests return the original job."""
    db.execute("BEGIN IMMEDIATE")
    explicit_chat = data.get("chatId")
    if explicit_chat is None and payload.get("previousJobId"):
        row = db.execute("SELECT chat FROM chat_turns WHERE owner=? AND job=?", (owner,payload["previousJobId"])).fetchone()
        if row is None:
            raise Problem(404, "The earlier chat turn is unavailable in this workspace.")
        explicit_chat = row["chat"]
    chat = ident(explicit_chat if explicit_chat is not None else secrets.token_urlsafe(18), "chat identifier")
    if db.execute("SELECT 1 FROM deleted_chat_ids WHERE fingerprint=?",(chat_fingerprint(owner,chat),)).fetchone():
        raise Problem(410,"This chat was deleted. Start a new chat to send a message.")
    turn = ident(data.get("turnId", secrets.token_urlsafe(18)), "turn identifier")
    parent = data.get("parentReportId") or None
    if parent:
        ident(parent, "saved report reference")
    request = {k: payload.get(k) for k in ("query", "direction", "previousDirection", "image", "marketFocus", "budget")}
    if payload.get("allowExternalAi") is True:
        request["allowExternalAi"]=True
    if parent:
        request["parentReportId"] = parent
    reference = data.get("contextTurnId")
    if reference is not None:
        ident(reference, "reference turn")
        found = db.execute("SELECT 1 FROM chat_turns WHERE owner=? AND chat=? AND id=? AND direction=? AND status='done'",
                           (owner,chat,reference,payload["direction"])).fetchone()
        if not found:
            raise Problem(404, "This earlier turn is unavailable for the selected chat and direction.")
        request["contextTurnId"] = reference
    for key, limit in (("displayQuery", 16000), ("attachmentName", 255)):
        if key in data and data[key] is not None:
            if not isinstance(data[key], str) or len(data[key]) > limit:
                raise Problem(400, "The attachment name or visible message is too long.")
            request[key] = data[key]
    raw = pack(request)
    signature = hashlib.sha256((raw + "\0" + (parent or "")).encode()).hexdigest()
    existing = db.execute("SELECT * FROM chat_turns WHERE owner=? AND chat=? AND id=?", (owner,chat,turn)).fetchone()
    if existing:
        if existing["fingerprint"] != signature:
            raise Problem(409, "This turn identifier was already used for a different message.")
        if existing["status"] != "error" or data.get("retry") is not True:
            return {"id": existing["job"], "chatId": chat, "turnId": turn, "status": existing["status"]}, False
    active = db.execute("SELECT 1 FROM chat_turns WHERE owner=? AND chat=? AND status IN ('queued','running')",
                        (owner,chat)).fetchone()
    if active:
        raise Problem(409, "This chat already has a reply in progress. Wait for it or open another chat.")
    capacity()
    timestamp = stamp()
    key = secrets.token_urlsafe(18)
    if existing:
        newer = db.execute("SELECT 1 FROM chat_turns WHERE owner=? AND chat=? AND seq>? LIMIT 1",
                           (owner,chat,existing["seq"])).fetchone()
        if newer:
            raise Problem(409, "A newer message already exists. Send a new message to revisit this turn.")
        db.execute("""UPDATE chat_turns SET status='queued',phase=NULL,error=NULL,started=NULL,finished=NULL,updated=?
                      WHERE owner=? AND chat=? AND id=?""", (timestamp,owner,chat,turn))
        key = existing["job"]
    else:
        conversation = db.execute("SELECT id FROM chats WHERE owner=? AND id=?", (owner,chat)).fetchone()
        if parent:
            if conversation:
                raise Problem(409, "A saved report can seed the first turn of a new chat.")
            match = db.execute("SELECT direction FROM reports WHERE owner=? AND id=?", (owner,parent)).fetchone()
            if not match or match["direction"] != payload["direction"]:
                raise Problem(404, "The saved report is unavailable for this workspace and direction.")
        if not conversation:
            if db.execute("SELECT COUNT(*) FROM chats WHERE owner=?", (owner,)).fetchone()[0] >= 100:
                raise Problem(507, "The 100-chat limit is reached. Delete an earlier chat to create another.")
            text = (request.get("displayQuery") or request["query"] or request.get("attachmentName") or "Product photo").strip()
            title = re.sub(r"^(?:product|question)\s*[:：]\s*", "", (text.splitlines() or [""])[0], flags=re.I).strip()[:82] or "New chat"
            db.execute("INSERT INTO chats VALUES(?,?,?,?,?,?,?)", (owner,chat,title,request["direction"],timestamp,timestamp,parent))
        totals = db.execute("""SELECT COUNT(*), COALESCE(SUM(stored_bytes),0),
                          SUM(CASE WHEN chat=? THEN 1 ELSE 0 END),
                          SUM(CASE WHEN chat=? THEN stored_bytes ELSE 0 END)
                          FROM chat_turns WHERE owner=?""", (chat,chat,owner)).fetchone()
        size = len(raw.encode())
        if totals[0] >= 600 or totals[1] + size > 96*1024**2:
            raise Problem(507, "Workspace chat storage is full. Delete an earlier chat to continue.")
        if (totals[2] or 0) >= MAX_CHAT_TURNS or (totals[3] or 0) + size > 24*1024**2:
            raise Problem(507, "This chat reached its history limit. Start a new chat to continue.")
        seq = (totals[2] or 0) + 1
        db.execute("""INSERT INTO chat_turns(owner,chat,id,job,seq,direction,status,fingerprint,request,created,updated,stored_bytes)
                      VALUES(?,?,?,?,?,?,'queued',?,?,?,?,?)""",
                   (owner,chat,turn,key,seq,request["direction"],signature,raw,timestamp,timestamp,size))
    db.execute("UPDATE chats SET updated=?,direction=? WHERE owner=? AND id=?", (timestamp,payload["direction"],owner,chat))
    return {"id":key, "chatId":chat, "turnId":turn, "status":"queued"}, True


def wants_product_memory(query):
    from product_investment import ORDER_COST_FOLLOWUP, REQUEST_LESSON, interest_subject, refers_to_estimate, selection_index

    if RESET_TOPIC.search(query) or REQUEST_LESSON.search(query):
        return False
    return bool(interest_subject(query) or refers_to_estimate(query) or ORDER_COST_FOLLOWUP.search(query) or
                PRODUCT_TOPIC.search(query) and (PRODUCT_REFERENCE.search(query) or selection_index(query) is not None) or
                re.search(r"\b(?:do|use) the same\b",query,re.I) and selection_index(query) is not None)


def memory_words(text):
    words = re.findall(r"[^\W\d_][\w'-]{2,}", str(text or "").casefold())
    return set(words[:250]) - COMMON_WORDS


def memory_rows(db, owner, row, before):
    # SQLite returns short text and scope flags. Report bodies are fetched only for a selected reference.
    return db.execute("""SELECT seq,
      substr(json_extract(request,'$.query'),1,1800) AS question,
      substr(CASE WHEN json_type(request,'$.attachmentName')='text' OR json_type(request,'$.image')='text'
                  THEN COALESCE(json_extract(request,'$.displayQuery'),'Attachment')
                  ELSE json_extract(request,'$.query') END,1,?) AS excerpt,
      substr(json_extract(result,'$.answer'),1,?) AS answer,
      json_extract(result,'$.kind') AS kind,
      json_type(request,'$.image')='text' AS has_photo,
      (json_type(result,'$.marketplace')='object' OR json_type(result,'$.trendRoundup')='object' OR
       json_type(result,'$.websiteScan')='object') AS market_scope,
      (json_array_length(result,'$.investmentContext.candidates')>0 OR json_array_length(result,'$.productCandidates')>0 OR
       json_array_length(result,'$.trendRoundup.records')>0 OR json_array_length(result,'$.websiteScan.products')>0 OR
       json_type(result,'$.launchResearch')='object' OR json_type(result,'$.productCategory')='object' OR
       json_type(result,'$.economicInputs')='object') AS has_product
      FROM chat_turns WHERE owner=? AND chat=? AND seq<? AND result IS NOT NULL
      AND seq>COALESCE((SELECT MAX(seq) FROM chat_turns WHERE owner=? AND chat=? AND seq<? AND direction<>?),0)
      ORDER BY seq DESC LIMIT ?""", (MEMORY_CHARS,MEMORY_CHARS,owner,row["chat"],before,owner,row["chat"],before,row["direction"],MAX_CHAT_TURNS))


def older_excerpts(history, query, recent_sequences):
    older = [past for past in history if past["seq"] not in recent_sequences and past["excerpt"] and past["answer"]]
    terms = memory_words(query)
    scored = [(len(terms & memory_words(past["excerpt"]))*2 + len(terms & memory_words(past["answer"])),past) for past in older]
    chosen = [past for score, past in sorted(scored,key=lambda pair:(pair[0],pair[1]["seq"]),reverse=True) if score]
    if RECALL.search(query):
        # Retain the start and the last substantive older exchange for vague requests such as “what did I say earlier?”
        seen = {past["seq"] for past in chosen}
        for past in (older[-1:] + older[:1]):
            if past["seq"] not in seen:
                chosen.append(past)
                seen.add(past["seq"])
    return [message for past in sorted(chosen[:MEMORY_TURNS],key=lambda item:item["seq"])
            for message in ({"role":"user","content":past["excerpt"]},{"role":"assistant","content":past["answer"]})]


def remembered_product(db, owner, row, payload, history, previous, reference):
    from product_investment import SUGGESTION_HEADING, SUGGESTION_INTENT, candidate_rows, keeps_product_context, product_photo_request

    direction_changed = payload.get("previousDirection") not in (None,row["direction"])
    if payload.get("image") or direction_changed and reference is None or not wants_product_memory(payload["query"]):
        return None, None
    for index, past in enumerate(history):
        question = past["question"] or ""
        structured = index == 0 or past["has_product"]
        suggested = past["kind"] == "general" and (SUGGESTION_INTENT.search(question) or SUGGESTION_HEADING.search(past["answer"] or ""))
        if structured or suggested or past["has_photo"]:
            if index == 0 and previous is not None:
                report = previous
            else:
                record = db.execute("SELECT result FROM chat_turns WHERE owner=? AND chat=? AND seq=? AND direction=?",
                                    (owner,row["chat"],past["seq"],row["direction"])).fetchone()
                report = json.loads(record["result"]) if record and record["result"] else None
            if candidate_rows(report):
                return (report if report is not previous else None), None
            if past["has_photo"] and past["kind"]=="general" and product_photo_request(question):
                if report and report.get("investmentContext",{}).get("photoIdentification"):
                    return (report if report is not previous else None), None
                # Reinspect a legacy chat upload locally. The old assistant's prose is not a product identifier.
                photo=db.execute("SELECT json_extract(request,'$.image') AS photo FROM chat_turns WHERE owner=? AND chat=? AND seq=? AND direction=?",
                                 (owner,row["chat"],past["seq"],row["direction"])).fetchone()
                return None, photo["photo"] if photo else None
        if RESET_TOPIC.search(question) or ((past["market_scope"] or past["kind"] != "general" or COMMERCE_TOPIC.search(question))
                                            and not (keeps_product_context(question) or wants_product_memory(question))):
            # An unrelated trade request starts a new investigation. A casual detour does not change the previous product.
            break
    return None, None


def start(db, owner, job_id):
    timestamp = stamp()
    changed = db.execute("""UPDATE chat_turns SET status='running',phase='research',started=?,updated=?
                           WHERE owner=? AND job=? AND status='queued'""", (timestamp,timestamp,owner,job_id))
    if not changed.rowcount:
        return None
    row = db.execute("SELECT * FROM chat_turns WHERE owner=? AND job=?", (owner,job_id)).fetchone()
    payload = json.loads(row["request"])
    messages = []
    external_history=[]
    previous = None
    recent_sequences = set()
    before = row["seq"]
    if payload.get("contextTurnId"):
        ref = db.execute("""SELECT t.seq,r.body FROM chat_turns t LEFT JOIN reports r
                           ON r.id=t.snapshot AND r.owner=t.owner AND r.direction=t.direction
                           WHERE t.owner=? AND t.chat=? AND t.id=? AND t.direction=?""",
                         (owner,row["chat"],payload["contextTurnId"],row["direction"])).fetchone()
        if ref:
            before = ref["seq"] + 1
    else:
        ref = None
    earlier = db.execute("""SELECT seq,direction,request,result FROM chat_turns WHERE owner=? AND chat=? AND seq<?
                            ORDER BY seq DESC LIMIT ?""", (owner,row["chat"],before,RECENT_TURNS))
    for past in earlier:
        if past["direction"] != row["direction"]:
            break
        if not past["result"]:
            continue
        recent_sequences.add(past["seq"])
        parsed = (json.loads(ref["body"])["report"] if ref and ref["body"] and past["seq"] == ref["seq"]
                  else json.loads(past["result"]))
        if previous is None:
            previous = parsed
        original_request=json.loads(past["request"])
        question = original_request["query"]
        if payload.get("allowExternalAi") is True and original_request.get("allowExternalAi") is True:
            original_result=json.loads(past["result"])
            if original_result.get("modelProvider")=="openai" and original_result.get("kind")=="general":
                external_history[0:0]=[{"role":"user","content":str(original_request.get("displayQuery") or question)[:1200]},
                                       {"role":"assistant","content":str(original_result.get("answer") or "")[:1200]}]
        decision = parsed.get("decision")
        answer = parsed.get("answer") or (decision.get("reason") if isinstance(decision,dict) else "") or parsed.get("title") or ""
        messages[0:0] = [{"role":"user","content":question[:1800]},{"role":"assistant","content":str(answer)[:1800]}]
    history = list(memory_rows(db,owner,row,before)) if before>1 else []
    investment_reference, product_photo = remembered_product(db,owner,row,payload,history,previous,ref)
    excerpts = older_excerpts(history,payload["query"],recent_sequences)
    if row["seq"] == 1:
        parent = db.execute("""SELECT r.body FROM chats c JOIN reports r ON r.id=c.parent_report AND r.owner=c.owner
                             WHERE c.owner=? AND c.id=? AND r.direction=?""",(owner,row["chat"],row["direction"])).fetchone()
        if parent:
            previous = json.loads(parent["body"])["report"]
            decision = previous.get("decision")
            messages = [{"role":"user","content":str(previous.get("query") or previous.get("title"))[:1800]},
                        {"role":"assistant","content":str(previous.get("answer") or (decision.get("reason") if isinstance(decision,dict) else "") or previous.get("title"))[:1800]}]
    return {**payload,"mode":"chat","messages":messages,"_externalHistory":external_history[-4:],
            "_investmentReference":investment_reference,"_productPhoto":product_photo,"_chatMemory":{"messages":excerpts}}, previous


def finish(db, owner, job_id, result=None, error=None):
    timestamp = stamp()
    raw = pack(result) if result is not None else None
    db.execute("""UPDATE chat_turns SET status=?,phase=NULL,result=?,error=?,updated=?,finished=?,
                  stored_bytes=length(CAST(request AS BLOB))+? WHERE owner=? AND job=?""",
               ("error" if error else "done",raw,error,timestamp,timestamp,len(raw.encode()) if raw else 0,owner,job_id))
    db.execute("""UPDATE chats SET updated=? WHERE owner=? AND id=(SELECT chat FROM chat_turns WHERE owner=? AND job=?)""",
               (timestamp,owner,owner,job_id))


def link_report(db, owner, chat, turn, snapshot, direction):
    if chat is None and turn is None:
        return
    ident(chat,"chat identifier")
    ident(turn,"turn identifier")
    updated = db.execute("""UPDATE chat_turns SET snapshot=? WHERE owner=? AND chat=? AND id=? AND status='done' AND direction=?""",
                         (snapshot,owner,chat,turn,direction))
    if not updated.rowcount:
        raise Problem(404, "The saved report could not be linked to this workspace's chat turn.")


def remove(db, owner, chat):
    db.execute("BEGIN IMMEDIATE")
    required_chat(db,owner,chat)
    if db.execute("SELECT 1 FROM chat_turns WHERE owner=? AND chat=? AND status IN ('queued','running')", (owner,chat)).fetchone():
        raise Problem(409,"A reply is in progress. Delete this chat after it finishes.")
    db.execute("DELETE FROM chat_turns WHERE owner=? AND chat=?", (owner,chat))
    db.execute("DELETE FROM chats WHERE owner=? AND id=?", (owner,chat))
    db.execute("INSERT INTO deleted_chat_ids VALUES(?)",(chat_fingerprint(owner,chat),))
    return {"deleted":chat}
