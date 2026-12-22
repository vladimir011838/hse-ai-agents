"""Локальный проверочный сервер. Сгенерированные usage не входят в метрики eval."""
import json
import os
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from support.agent import Agent
from support.web import make_server

Q = "anna.belova@example.com Верните деньги за A-107"


def call(name, args, cid="c1"):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"type": "function","id": cid,"function":{"name": name, "arguments": json.dumps(args)}}]}


def response(message, usage=21):
    return {"choices":[{"message": message}], "usage":{"total_tokens":usage}}


class Fixture(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, self.headers.get("Authorization"),body))
        messages = body["messages"]
        if messages[-1]["role"] == "user":
            payload = response(call("get_order",{"order_id":"A-107"}))
        else:
            payload = response(call("refund",{"order_id":"A-107"},"c2"),17)
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class ProtocolTest(unittest.TestCase):
    def serve(self, server):
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval":0.02}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_llm_http(self):
        server = ThreadingHTTPServer(("127.0.0.1",0),Fixture)
        server.requests = []
        url = self.serve(server)
        agent = Agent("llm")
        self.addCleanup(agent.close)
        with patch.dict(os.environ, LLM_MODEL="fixture",LLM_BASE_URL=url+"/v1/",
                        LLM_API_KEY="test-value",LLM_DISABLE_THINKING="0"):
            r = agent.start(Q)
        self.assertEqual(r["status"],"pending")
        self.assertEqual(r["tokens"],38)
        self.assertEqual(len(server.requests),2)
        path,auth,body = server.requests[-1]
        self.assertEqual((path,auth),("/v1/chat/completions","Bearer test-value"))
        self.assertEqual(body["model"],"fixture")
        self.assertIn("tools",body)
        self.assertEqual(body["messages"][-1]["tool_call_id"],"c1")
        self.assertNotIn("anna.belova@",str(body))
        self.assertNotIn(r["token"],str(body))
        self.assertNotIn("test-value",str(r))
        self.assertEqual(agent.confirm(r["token"],True)["status"],"done")

    def test_bad_args_and_permissions(self):
        for message in [call("refund",{"order_id":"A-107"}),
                        call("get_order",{"order_id":"A-112"}),
                        call("refund",{"order_id":"A-107","approved":"true"}),
                        call("find_orders",{"email":"other@example.com"}),
                        call("unknown",{})]:
            agent = Agent("llm",model=lambda *a,**kw:response(message))
            self.addCleanup(agent.close)
            self.assertIn(agent.start(Q)["status"],("invalid","denied"))
            self.assertFalse(agent.pending)

    def test_unavailable_usage(self):
        agent = Agent("llm",model=lambda *a,**kw:response({"role":"assistant","content":"Ответ"},None))
        self.addCleanup(agent.close)
        self.assertIsNone(agent.start("Здравствуй")["tokens"])

    def test_ui_routes(self):
        server = make_server("local",0)
        url = self.serve(server)
        def post(path, **data):
            req = urllib.request.Request(url+"/api/"+path, data=json.dumps(data).encode(),
                        headers={"Content-Type":"application/json","Origin":url})
            with urllib.request.urlopen(req,timeout=3) as reply:
                return json.load(reply)
        with urllib.request.urlopen(url,timeout=3) as page:
            self.assertIn("Поддержка курсов",page.read().decode())
        sid = post("new")["sid"]
        sid2 = post("new")["sid"]
        start = post("chat",sid=sid,text=Q)
        self.assertIn("7920",start["answer"])
        with self.assertRaises(urllib.error.HTTPError):
            post("confirm",sid=sid2,token=start["token"],approve=True)
        finish = post("confirm",sid=sid,token=start["token"],approve=True)
        self.assertEqual(finish["status"],"done")
        self.assertEqual(post("chat",sid=sid2,text=Q)["status"],"pending")
        with self.assertRaises(urllib.error.HTTPError):
            post("confirm",sid=sid,token=start["token"],approve=True)
        sid3 = post("new",sid=sid)["sid"]
        self.assertNotEqual(sid3,sid)
        for sess in server.sessions.values():
            sess.agent.close()
