"""Exercise the public WSGI job API locally with distinct signed cookies on one IP."""
import io
import json
import os
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import app


def request(cookie, method, path, data=None):
    body=json.dumps(data).encode() if data else b""
    env={"wsgi.url_scheme":"https","PATH_INFO":path,"REQUEST_METHOD":method,"REMOTE_ADDR":"192.0.2.17",
         "HTTP_X_REAL_IP":"192.0.2.17","HTTP_HOST":"audit.example","HTTP_COOKIE":cookie,
         "CONTENT_TYPE":"application/json","CONTENT_LENGTH":str(len(body)),"wsgi.input":io.BytesIO(body)}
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
                code,headers,error=request(owners[0],"POST","/api/research",turn("next",3))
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
