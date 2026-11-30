import json
import logging
import threading
import time
import urllib.request
from urllib.parse import quote
from .content import MAX_FILE, UserError
from .engine import message

class Telegram:
    def __init__(self, token, engine, webhook="", secret=""):
        self.token, self.engine, self.webhook, self.secret = token, engine, webhook, secret
        self.stop = threading.Event()
        self.health = "disabled" if not token else "not_started"

    def api(self, method, payload, timeout=40):
        req = urllib.request.Request(f"https://api.telegram.org/bot{self.token}/{method}", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            value = json.load(response)
        if not value.get("ok"):
            raise UserError("Telegram временно недоступен. Попробуй ещё раз.")
        return value["result"]

    def download(self, document):
        if document.get("file_size", 0) > MAX_FILE:
            raise UserError("Файл слишком большой. Максимальный размер — 10 МБ.")
        name = document.get("file_name", "document")
        if name.rsplit(".", 1)[-1].lower() not in ("docx", "pdf"):
            raise UserError("Сейчас я умею работать с текстом, DOCX и текстовыми PDF.")
        info = self.api("getFile", {"file_id": document["file_id"]})
        url = f'https://api.telegram.org/file/bot{self.token}/' + quote(info["file_path"], safe="/")
        with urllib.request.urlopen(url, timeout=45) as response:
            data = response.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise UserError("Файл слишком большой. Максимальный размер — 10 МБ.")
        return {"name": name, "data": data}

    def process(self, update):
        uid = update.get("update_id")
        if type(uid) is not int:
            raise UserError("Некорректное событие Telegram.")
        with self.engine.repo.lock("telegram-updates"):
            cached = self.engine.repo.get_update(uid)
            if cached is not None:
                return cached
            callback = update.get("callback_query")
            incoming = callback.get("message", {}) if callback else update.get("message", {})
            user = callback.get("from", {}) if callback else incoming.get("from", {})
            chat = incoming.get("chat", {})
            if not incoming or not user.get("id") or not chat.get("id") or chat.get("type") != "private" or user.get("id") != chat.get("id"):
                return []
            identity = f'telegram:{user["id"]}:{chat["id"]}'
            try:
                if callback:
                    try:
                        self.api("answerCallbackQuery", {"callback_query_id": callback["id"]})
                    except Exception:
                        pass
                    messages = self.engine.turn(identity, callback=callback.get("data"))
                elif incoming.get("document"):
                    if self.engine.state(identity)["status"] == "QUIZ_ACTIVE":
                        raise UserError("Сейчас идёт тест. Заверши его или отправь /reset перед новым материалом.")
                    messages = self.engine.turn(identity, file=self.download(incoming["document"]))
                elif isinstance(incoming.get("text"), str):
                    messages = self.engine.turn(identity, text=incoming["text"])
                else:
                    raise UserError("Сейчас я умею работать с текстом, DOCX и текстовыми PDF. Фото, аудио и сканы пока не поддерживаются.")
            except UserError as e:
                messages = [message(str(e), "error")]
            except Exception:
                messages = [message("Не удалось обработать сообщение. Попробуй ещё раз.", "error")]
            outgoing = []
            for item in messages:
                # Conservative limit counts UTF-16 code units, including emoji.
                text = item["text"]
                pieces, current, length = [], "", 0
                for character in text:
                    count = 2 if ord(character) > 65535 else 1
                    if length + count > 3500:
                        pieces.append(current)
                        current, length = "", 0
                    current += character
                    length += count
                if current:
                    pieces.append(current)
                for i, piece in enumerate(pieces):
                    markup = {"inline_keyboard": [[b] for b in item["buttons"]]} if i == len(pieces) - 1 else {"inline_keyboard": []}
                    outgoing.append({"chat_id": chat["id"], "text": piece, "reply_markup": markup})
            self.engine.repo.put_update(uid, outgoing)
            return outgoing

    def start(self):
        threading.Thread(target=self.run, daemon=True, name="telegram-polling").start()

    def run(self):
        offset = int(self.engine.repo.meta("telegram_offset") or 0)
        try:
            info = self.api("getWebhookInfo", {})
            if info.get("url"):
                self.health = "webhook_conflict"
                logging.error("Polling not started: existing webhook. Remove it explicitly before local polling.")
                return
            self.api("getMe", {})
        except Exception:
            self.health = "connection_error"
            logging.error("Cannot connect to Telegram. Check local token and network.")
            return
        self.health = "connected"
        while not self.stop.is_set():
            try:
                updates = self.api("getUpdates", {"offset": offset, "timeout": 25, "allowed_updates": ["message", "callback_query"]})
                for update in updates:
                    if self.webhook:
                        req = urllib.request.Request(self.webhook, data=json.dumps(update).encode(), headers={"Content-Type": "application/json", "X-Study-Secret": self.secret})
                        with urllib.request.urlopen(req, timeout=600) as response:
                            response.read()
                    else:
                        for outgoing in self.process(update):
                            self.api("sendMessage", outgoing)
                    offset = update["update_id"] + 1
                    self.engine.repo.meta("telegram_offset", offset)
                self.health = "connected"
            except Exception:
                self.health = "retrying"
                logging.warning("Telegram delivery failed; retrying without exposing request URLs.")
                self.stop.wait(5)
