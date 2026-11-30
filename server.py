"""Mobile study service with ephemeral sessions and verified questions."""
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from study.content import UserError
from study.mobile import Generator, Sessions

ROOT = Path(__file__).resolve().parent

def load_env():
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))

load_env()
cookie_key = secrets.token_hex(32)
mode = os.getenv("RAZBOR_MODE", "rules").strip().lower()
public_origin = os.getenv("PUBLIC_ORIGIN", os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/")
public_host = urlsplit(public_origin).netloc
if public_origin and (urlsplit(public_origin).scheme != "https" or not public_host or urlsplit(public_origin).path):
    raise RuntimeError("PUBLIC_ORIGIN must be an HTTPS origin without a path")
sessions = Sessions(Generator(
    key=os.getenv("GIGACHAT_AUTH_KEY", "") if mode == "gigachat" else os.getenv("OPENAI_API_KEY", "") if mode == "openai" else "",
    model=os.getenv("GIGACHAT_MODEL", "GigaChat-2") if mode == "gigachat" else os.getenv("OLLAMA_MODEL", "gemma4:e2b") if mode == "ollama" else os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
    mode=mode,
))
rates = defaultdict(deque)
rate_lock = __import__("threading").Lock()

class Handler(BaseHTTPRequestHandler):
    server_version = "StudyLocal"

    def setup(self):
        super().setup()
        self.connection.settimeout(65)

    def log_message(self, format, *args):
        # Do not log materials, credentials, callback data, or cookies.
        pass

    def identity(self):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
            raw = cookies.get("razbor_mobile")
            raw = raw.value if raw else ""
            sid, signature = raw.split(".", 1)
            expected = hmac.new(cookie_key.encode(), sid.encode(), hashlib.sha256).hexdigest()
            if len(sid) != 32 or not hmac.compare_digest(signature, expected):
                raise ValueError()
            self.session_cookie = None
        except Exception:
            sid = secrets.token_hex(16)
            signature = hmac.new(cookie_key.encode(), sid.encode(), hashlib.sha256).hexdigest()
            self.session_cookie = f"razbor_mobile={sid}.{signature}; Path=/; HttpOnly; SameSite=Strict"
            if public_origin:
                self.session_cookie += "; Secure"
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
        return host in (f"localhost:{port}", f"127.0.0.1:{port}") or bool(public_host and host == public_host)

    def do_GET(self):
        if not self.valid_host():
            return self.send(403, {"error": "Недопустимый адрес."})
        path = urlsplit(self.path).path
        if path == "/api/health":
            return self.send(200, {"ok": True, "product": "mobile-five-question-mvp", "mode": sessions.generator.mode})
        identity = self.identity()
        if path == "/api/session":
            return self.send(200, sessions.view(identity))
        files = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "application/javascript; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8"), "/favicon.svg": ("favicon.svg", "image/svg+xml"), "/study-orbit.svg": ("study-orbit.svg", "image/svg+xml")}
        if path in files:
            name, mime = files[path]
            return self.send(200, (ROOT / "web" / name).read_bytes(), mime)
        self.send(404, {"error": "Страница не найдена."})

    def do_POST(self):
        # Bounded read before rejection avoids resetting unread Windows sockets.
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.send(400, {"error": "Некорректный размер запроса."})
        if not 0 < size <= 32768:
            return self.send(413, {"error": "Запрос слишком большой."})
        raw_body = self.rfile.read(size)
        if not self.valid_host():
            return self.send(403, {"error": "Недопустимый адрес."})
        expected_origin = public_origin or "http://" + self.headers.get("Host", "")
        if self.headers.get("Origin") != expected_origin:
            return self.send(403, {"error": "Запрос разрешён только с сайта «Разбор»."})
        identity = self.identity()
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 32768:
                return self.send(413, {"error": "Запрос слишком большой."})
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self.send(415, {"error": "Ожидается JSON."})
            body = json.loads(raw_body)
            if not isinstance(body, dict):
                raise ValueError()
            with rate_lock:
                now = time.monotonic()
                for key in list(rates):
                    if not rates[key] or rates[key][-1] < now - 60:
                        del rates[key]
                queue = rates[identity]
                global_queue = rates["global"]
                for q in (queue, global_queue):
                    while q and q[0] < now - 60:
                        q.popleft()
                if len(queue) >= 30 or len(global_queue) >= 120:
                    return self.send(429, {"error": "Слишком много запросов. Подожди минуту."})
                queue.append(now)
                global_queue.append(now)
            path = urlsplit(self.path).path
            if path == "/api/quiz":
                if set(body) == {"sample"} and body["sample"] is True:
                    result = sessions.create(identity, sample=True)
                elif set(body) == {"text"}:
                    result = sessions.create(identity, text=body["text"])
                else:
                    raise ValueError()
            elif path == "/api/answer":
                if set(body) != {"quiz_id", "index", "option"}:
                    raise ValueError()
                result = sessions.answer(identity, **body)
            elif path == "/api/reset":
                if body:
                    raise ValueError()
                result = sessions.reset(identity)
            else:
                return self.send(404, {"error": "Маршрут не найден."})
            self.send(200, result)
        except UserError as error:
            self.send(400, {"error": str(error)})
        except (ValueError, TypeError, KeyError):
            self.send(400, {"error": "Некорректный запрос."})
        except Exception:
            logging.error("Mobile operation failed; details suppressed")
            self.send(500, {"error": "Не удалось обработать запрос. Обнови страницу для восстановления сессии."})

if __name__ == "__main__":
    host = os.getenv("HOST", "0.0.0.0" if os.getenv("RENDER") else "127.0.0.1")
    if host != "127.0.0.1" and not public_origin:
        raise SystemExit("Public binding requires PUBLIC_ORIGIN or RENDER_EXTERNAL_URL")
    server = ThreadingHTTPServer((host, int(os.getenv("PORT", "8765"))), Handler)
    server.daemon_threads = True
    stop_cleanup = threading.Event()
    def cleanup():
        while not stop_cleanup.wait(30):
            sessions.purge()
    threading.Thread(target=cleanup, daemon=True, name='session-cleanup').start()
    print(f"Razbor mobile: http://127.0.0.1:{server.server_address[1]}", flush=True)
    print(f"Generation mode: {sessions.generator.mode}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_cleanup.set()
        server.server_close()
