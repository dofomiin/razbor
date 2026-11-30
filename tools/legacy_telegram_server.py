"""Single-process localhost server. No framework or browser build required."""
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from collections import defaultdict, deque
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from study.content import UserError
from study.engine import Engine
from study.llm import OpenAI
from study.storage import Repository
from study.telegram import Telegram

ROOT = Path(__file__).resolve().parent

def load_env():
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))

load_env()
repo = Repository(ROOT / "data" / "study.db")
cookie_key = repo.meta("cookie_key") or repo.meta("cookie_key", secrets.token_hex(32))
engine = Engine(repo, OpenAI(os.getenv("OPENAI_API_KEY", ""), os.getenv("OPENAI_MODEL", "gpt-4o-mini")))
telegram = Telegram(os.getenv("TELEGRAM_BOT_TOKEN", ""), engine, os.getenv("N8N_WEBHOOK_URL", ""), os.getenv("AUTOMATION_SECRET", ""))
rates = defaultdict(deque)
rate_lock = __import__("threading").Lock()

class Handler(BaseHTTPRequestHandler):
    server_version = "StudyLocal"

    def log_message(self, format, *args):
        # Do not log materials, credentials, callback data, or cookies.
        pass

    def identity(self):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
            raw = cookies.get("study_session")
            raw = raw.value if raw else ""
            sid, signature = raw.split(".", 1)
            expected = hmac.new(cookie_key.encode(), sid.encode(), hashlib.sha256).hexdigest()
            if len(sid) != 32 or not hmac.compare_digest(signature, expected):
                raise ValueError()
            self.session_cookie = None
        except Exception:
            sid = secrets.token_hex(16)
            signature = hmac.new(cookie_key.encode(), sid.encode(), hashlib.sha256).hexdigest()
            self.session_cookie = f"study_session={sid}.{signature}; Path=/; HttpOnly; SameSite=Strict; Max-Age=2592000"
        return "browser:" + sid

    def send(self, status, data, content_type="application/json; charset=utf-8"):
        body = json.dumps(data, ensure_ascii=False).encode() if isinstance(data, (dict, list)) else data
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        if getattr(self, "session_cookie", None):
            self.send_header("Set-Cookie", self.session_cookie)
        self.end_headers()
        self.wfile.write(body)

    def valid_host(self):
        host = self.headers.get("Host", "")
        port = self.server.server_address[1]
        return host in (f"localhost:{port}", f"127.0.0.1:{port}")

    def do_GET(self):
        if not self.valid_host():
            return self.send(403, {"error": "Недопустимый адрес."})
        identity = self.identity()
        path = urlsplit(self.path).path
        if path == "/api/session":
            if not repo.get(identity):
                engine.turn(identity, text="/start")
            return self.send(200, engine.public(identity))
        if path == "/api/health":
            return self.send(200, {"ok": True, "openai": bool(engine.llm.key), "telegram": telegram.health, "orchestration": "n8n" if telegram.webhook else "standalone"})
        files = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "application/javascript; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8"), "/favicon.svg": ("favicon.svg", "image/svg+xml")}
        if path in files:
            name, mime = files[path]
            return self.send(200, (ROOT / "web" / name).read_bytes(), mime)
        self.send(404, {"error": "Страница не найдена."})

    def do_POST(self):
        if not self.valid_host():
            return self.send(403, {"error": "Недопустимый адрес."})
        path = urlsplit(self.path).path
        try:
            if path == "/api/automation/turn":
                secret = os.getenv("AUTOMATION_SECRET", "")
                if not secret or not hmac.compare_digest(self.headers.get("X-Study-Secret", ""), secret):
                    logging.warning("Rejected unauthorized automation request")
                    return self.send(401, {"error": "Unauthorized"})
            else:
                if self.headers.get("Origin") != "http://" + self.headers.get("Host", ""):
                    return self.send(403, {"error": "Запрос разрешён только из локального приложения."})
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > 14 * 1024 * 1024:
                return self.send(413, {"error": "Файл слишком большой. Максимальный размер — 10 МБ."})
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self.send(415, {"error": "Неверный формат запроса."})
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise UserError("Неверный формат запроса.")
            if path == "/api/automation/turn":
                return self.send(200, {"messages": telegram.process(body.get("update", body))})
            identity = self.identity()
            with rate_lock:
                queue = rates[identity]
                now = time.monotonic()
                while queue and queue[0] < now - 60:
                    queue.popleft()
                if len(queue) >= 45:
                    return self.send(429, {"error": "Слишком много сообщений. Подожди минуту."})
                queue.append(now)
            if path != "/api/turn":
                return self.send(404, {"error": "Маршрут не найден."})
            allowed = {"text", "callback", "file", "sample", "expected"}
            if set(body) - allowed or sum(bool(body.get(k)) for k in ("text", "callback", "file", "sample")) != 1 or ("sample" in body and type(body["sample"]) is not bool):
                raise UserError("Отправь один материал или один ответ.")
            if body.get("file"):
                uploaded = body["file"]
                if not isinstance(uploaded, dict) or not isinstance(uploaded.get("name"), str) or not isinstance(uploaded.get("base64"), str):
                    raise UserError("Не удалось прочитать файл.")
                try:
                    body["file"] = {"name": uploaded["name"], "data": base64.b64decode(uploaded["base64"], validate=True)}
                except Exception:
                    raise UserError("Не удалось прочитать файл.") from None
            engine.turn(identity, **body)
            self.send(200, engine.public(identity))
        except (UserError, ValueError, TypeError) as e:
            error = str(e) if isinstance(e, UserError) else "Некорректный запрос. Попробуй ещё раз."
            self.send(400, {"error": error})
        except Exception:
            logging.error("HTTP operation failed (details suppressed)")
            self.send(500, {"error": "Не удалось обработать запрос. Попробуй ещё раз."})

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    host = os.getenv("HOST", "127.0.0.1")
    if host != "127.0.0.1":
        raise SystemExit("This local MVP binds to 127.0.0.1. Use Telegram on your phone; public/LAN hosting needs a separate configuration.")
    if telegram.webhook and not telegram.secret:
        raise SystemExit("N8N_WEBHOOK_URL requires AUTOMATION_SECRET.")
    if os.getenv("TELEGRAM_ENABLED", "false").lower() == "true":
        if telegram.token:
            telegram.start()
        else:
            logging.warning("Telegram disabled: TELEGRAM_BOT_TOKEN is empty.")
    server = ThreadingHTTPServer((host, int(os.getenv("PORT", "8765"))), Handler)
    print(f"Study Assistant: http://127.0.0.1:{server.server_address[1]}", flush=True)
    print("OpenAI: " + ("configured" if engine.llm.key else "demo only; no key"), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        telegram.stop.set()
        server.server_close()
