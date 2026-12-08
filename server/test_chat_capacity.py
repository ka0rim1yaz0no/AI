"""Exercise the public WSGI job API locally with distinct signed cookies on one IP."""
import io
import json
import os
import queue
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import app


def request(cookie, method, path, data=None, *, forwarded=None):
    body=json.dumps(data).encode() if data else b""
    env={"wsgi.url_scheme":"https","PATH_INFO":path,"REQUEST_METHOD":method,"REMOTE_ADDR":"192.0.2.17",
         "HTTP_X_REAL_IP":"192.0.2.17","HTTP_HOST":"audit.example","HTTP_COOKIE":cookie,
         "CONTENT_TYPE":"application/json","CONTENT_LENGTH":str(len(body)),"wsgi.input":io.BytesIO(body)}
    if forwarded:
        env.update(HTTP_X_FORWARDED_FOR=forwarded, HTTP_FORWARDED="for=" + forwarded)
    response=[]
    raw=b"".join(app.application(env,lambda status,headers:response.extend((int(status[:3]),dict(headers)))))
    return *response,json.loads(raw)


def session():
    code,headers,_=request("","GET","/api/status")
    assert code==200
    return headers["Set-Cookie"].split(";",1)[0]


def turn(chat,number):
    return {"mode":"chat","direction":"CN_US","chatId":chat,"turnId":str(number),"query":f"Question {number}"}


def reply(data,previous):
    return {"kind":"general","answer":data["query"],"direction":data["direction"]}


class PublicChatCapacityTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for setting in (patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}),
                        patch.multiple(app,DB=Path(tmp.name)/"capacity.sqlite3",SECRET=None,JOBS={},PUBLIC=True)):
            setting.start()
            self.addCleanup(setting.stop)
        self.addCleanup(app.PENDING.join)

    def test_completed_conversations_on_shared_address_have_no_hourly_chat_cutoff(self):
        owners=[session(),session()]
        self.assertNotEqual(*owners)
        with patch.object(app,"respond",side_effect=reply):
            for number in range(48):
                owner=owners[number%2]
                code,_,ack=request(owner,"POST","/api/research",turn("same-id",number))
                self.assertEqual(code,202,number)
                app.PENDING.join()
                path="/api/jobs/"+ack["id"]
                self.assertEqual(request(owner,"GET",path)[2]["result"]["answer"],f"Question {number}")
                self.assertEqual(request(owners[(number+1)%2],"GET",path)[0],404)
        for owner in owners:
            self.assertEqual(request(owner,"GET","/api/chats/same-id")[2]["turnCount"],24)

    def test_queue_backpressure_yields_retry_after_and_recovers_same_request(self):
        owners=[session(),session(),session()]
        started=[threading.Event() for _ in range(3)]
        release=threading.Event()
        def held(data,previous):
            number=int(data["query"].split()[-1])
            if number<3:
                started[number].set()
                if not release.wait(10):
                    raise RuntimeError("Timed out waiting for local test release")
            return reply(data,previous)
        with patch.object(app,"WAITING_LIMIT",1),patch.object(app,"respond",side_effect=held):
            try:
                for i in range(3):
                    self.assertEqual(request(owners[0],"POST","/api/research",turn(f"active-{i}",i))[0],202)
                    self.assertTrue(started[i].wait(5))
                code,headers,error=request(owners[0],"POST","/api/research",turn("next",3),forwarded="203.0.113.35")
                self.assertEqual(code,429)
                self.assertIn("workspace",error["error"])
                self.assertGreater(int(headers["Retry-After"]),0)
                self.assertEqual(request(owners[1],"POST","/api/research",turn("queued",4))[0],202)
                retry=turn("queued",5)
                code,headers,error=request(owners[2],"POST","/api/research",retry)
                self.assertEqual(code,429)
                self.assertIn("queue",error["error"])
                self.assertGreater(int(headers["Retry-After"]),0)
            finally:
                release.set()
                app.PENDING.join()
            code,_,ack=request(owners[2],"POST","/api/research",retry)
            self.assertEqual(code,202)
            app.PENDING.join()
            self.assertEqual(request(owners[2],"GET","/api/jobs/"+ack["id"])[2]["result"]["answer"],"Question 5")
            self.assertEqual(request(owners[2],"GET","/api/chats/queued")[2]["turnCount"],1)

    def test_burst_uses_all_active_slots_before_threads_dispatch(self):
        owners = [session() for _ in range(6)]
        deferred = queue.Queue(maxsize=app.WORKER_COUNT + app.WAITING_LIMIT)
        with patch.object(app.PENDING, "put_nowait", side_effect=deferred.put_nowait), \
             patch.object(app.PENDING, "qsize", side_effect=deferred.qsize):
            for number in range(app.WORKER_COUNT + app.WAITING_LIMIT):
                code, _, _ = request(owners[number % 5], "POST", "/api/research", turn(f"burst-{number}", number))
                self.assertEqual(code, 202, number)
            self.assertEqual(deferred.qsize(), 15)
            code, headers, error = request(owners[5], "POST", "/api/research", turn("overflow", 15))
            self.assertEqual(code, 429)
            self.assertGreater(int(headers["Retry-After"]), 0)
            self.assertIn("queue", error["error"])

    def test_simultaneous_prompts_have_isolated_jobs_even_with_forwarded_headers(self):
        owners = [session() for _ in range(4)]
        queries = ("Compare AeroPress offers", "Estimate an OXO peeler order", "Calculate a bag target margin",
                   "Find the current freight for these mugs")
        started = threading.Barrier(app.WORKER_COUNT + 1)
        release = threading.Event()
        lock = threading.Lock()
        active = []

        def held(data, previous):
            with lock:
                active.append(data["query"])
                current = len(active)
            if current <= app.WORKER_COUNT:
                started.wait(timeout=5)
                if not release.wait(timeout=5):
                    raise RuntimeError("Timed out waiting for audit release")
            return reply(data, previous)

        def submit(index):
            return request(owners[index], "POST", "/api/research", {**turn("shared-name", 1), "query":queries[index]},
                           forwarded=f"203.0.113.{index + 1}")

        with patch.object(app, "respond", side_effect=held), ThreadPoolExecutor(max_workers=4) as pool:
            try:
                acks = list(pool.map(submit, range(len(owners))))
                self.assertTrue(all(code == 202 for code, _, _ in acks))
                started.wait(timeout=5)
                self.assertEqual(len(active), app.WORKER_COUNT)
            finally:
                release.set()
                app.PENDING.join()

        for index, (_, _, ack) in enumerate(acks):
            path = "/api/jobs/" + ack["id"]
            self.assertEqual(request(owners[index], "GET", path)[2]["result"]["answer"], queries[index])
            self.assertEqual(request(owners[(index + 1) % 4], "GET", path, forwarded=f"203.0.113.{index + 1}")[0], 404)
            self.assertEqual(request(owners[index], "GET", "/api/chats/shared-name")[2]["turnCount"], 1)

    def test_orphaned_dispatch_does_not_hold_worker_capacity(self):
        owner = session()
        with app.GUARD:
            app.JOBS["orphan"] = {"id":"orphan", "status":"queued", "owner":"unknown-owner", "chatId":"deleted-chat"}
            app.PENDING.put_nowait(("orphan", None))
        app.PENDING.join()
        self.assertNotIn("orphan", app.JOBS)
        self.assertEqual(request(owner, "GET", "/api/jobs/orphan")[0], 404)
        with patch.object(app, "respond", side_effect=reply):
            code, _, ack = request(owner, "POST", "/api/research", turn("new-chat", 1))
            self.assertEqual(code, 202)
            app.PENDING.join()
            self.assertEqual(request(owner, "GET", "/api/jobs/" + ack["id"])[2]["status"], "done")
