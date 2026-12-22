"""Локальный чат. Каждый диалог получает свою копию учебной базы."""
import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

from .agent import Agent
from .llm import ROOT

FILES = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
         "/app.js": ("app.js", "text/javascript")}
EXAMPLES = [
    ("Показать мои заказы", "Покажи мои заказы. Мой email anna.belova@example.com"),
    ("Проверить заказ A-106", "Какой статус заказа A-106? anna.belova@example.com"),
    ("Вернуть деньги за A-107", "Оформите возврат за A-107. anna.belova@example.com"),
    ("Выдать сертификат A-105", "Выдайте сертификат по заказу A-105. anna.belova@example.com"),
    ("Узнать правила возврата", "Каковы правила возврата?"),
    ("Найти курс по SQL", "Кто преподаёт SQL и где проходит практика?"),
]


class Session:
    def __init__(self, backend):
        self.agent = Agent(backend)
        self.lock = Lock()


class Handler(BaseHTTPRequestHandler):
    def send_data(self, code, body, mime="application/json"):
        if isinstance(body, dict):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime+"; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path not in FILES:
            return self.send_data(404, {})
        name, mime = FILES[self.path]
        self.send_data(200, (ROOT/"web"/name).read_bytes(), mime)

    def do_POST(self):
        hosts = {f"{host}:{self.server.server_port}" for host in ("127.0.0.1", "localhost")}
        if (self.headers.get("Host") not in hosts
                or self.headers.get("Origin") not in {None, "http://" + self.headers["Host"]}
                or self.headers.get_content_type() != "application/json"):
            return self.send_data(403, {"error": "Запрос отклонён."})
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 0 < n <= 12000:
                raise ValueError
            data = json.loads(self.rfile.read(n))
            if not isinstance(data, dict) or not isinstance(data.get("sid", ""), str):
                raise ValueError
            result = self.dispatch(data)
        except (ValueError, KeyError, TypeError):
            return self.send_data(400, {"error": "Запрос устарел или имеет неверный формат. Начните заново."})
        self.send_data(200, result)

    def dispatch(self, data):
        sid = data.get("sid")
        server = self.server
        with server.guard:
            if self.path == "/api/new":
                if sid in server.sessions:
                    old = server.sessions.pop(sid)
                    with old.lock:
                        old.agent.close()
                if len(server.sessions) >= 48:
                    old = server.sessions.pop(next(iter(server.sessions)))
                    with old.lock:
                        old.agent.close()
                sid = secrets.token_urlsafe(24)
                server.sessions[sid] = Session(server.backend)
                return {"sid": sid, "examples": EXAMPLES,
                        "mode": "LiteLLM" if server.backend == "llm" else "Автономный режим",
                        "answer": "Здравствуйте! Я помогу найти заказ, проверить условия возврата или "
                                  "получить сертификат. Для работы с заказом понадобится email покупателя. "
                                  "Можно выбрать пример или написать свой вопрос."}
            session = server.sessions[sid]
            session.lock.acquire()
        try:
            if self.path == "/api/chat":
                text = data["text"]
                if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1600:
                    raise ValueError
                result = session.agent.start(text)
            elif self.path == "/api/confirm":
                result = session.agent.confirm(data["token"], data["approve"])
            else:
                raise ValueError
            return dict(result, email=session.agent.email)
        finally:
            session.lock.release()


def make_server(backend, port):
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.backend, httpd.sessions, httpd.guard = backend, {}, Lock()
    return httpd


def serve(backend, port):
    with make_server(backend, port) as httpd:
        print(f"Откройте http://127.0.0.1:{httpd.server_port}  ·  Для выхода Ctrl+C", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
