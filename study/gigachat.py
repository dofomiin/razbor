"""GigaChat transport with cached OAuth and verified TLS."""

import json
import logging
import ssl
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .content import UserError
from .gemma_quiz import generate_verified

AUTH_URL = 'https://ngw.devices.sberbank.ru:9443/api/v2/oauth'
CHAT_URL = 'https://api.giga.chat/v1/chat/completions'
CA_FILE = Path(__file__).resolve().parents[1] / 'certs' / 'russian_trusted_root_ca.crt'


class GigaChatClient:
    def __init__(self, key):
        self.key = key.strip()
        self.token = ''
        self.expires = 0
        context = ssl.create_default_context()
        context.load_verify_locations(cafile=str(CA_FILE))
        self.http = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context))

    def post(self, url, data, headers, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        request = urllib.request.Request(url, data=data, headers=headers)
        with self.http.open(request, timeout=remaining) as response:
            return json.load(response)

    def request(self, _client, model, system, data, schema, deadline, tokens):
        try:
            if not self.token or time.time() >= self.expires - 60:
                result = self.post(
                    AUTH_URL, urllib.parse.urlencode({'scope': 'GIGACHAT_API_PERS'}).encode(),
                    {'Content-Type': 'application/x-www-form-urlencoded',
                     'Authorization': 'Basic ' + self.key, 'RqUID': str(uuid.uuid4())}, deadline,
                )
                self.token = result['access_token']
                self.expires = result['expires_at'] / 1000
            payload = {
                'model': model, 'temperature': 0.1, 'max_tokens': tokens, 'stream': False,
                'messages': [{'role': 'system', 'content': system},
                             {'role': 'user', 'content': json.dumps(data, ensure_ascii=False)}],
                'response_format': {'type': 'json_schema', 'schema': schema, 'strict': True},
            }
            result = self.post(CHAT_URL, json.dumps(payload).encode(),
                               {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.token}, deadline)
            choice = result['choices'][0]
            if choice.get('finish_reason') != 'stop':
                logging.warning('GigaChat response did not complete: %s', choice.get('finish_reason') if choice.get('finish_reason') in ('length', 'blacklist', 'function_call') else 'unknown')
                raise ValueError('Incomplete response')
            return json.loads(choice['message']['content'])
        except urllib.error.HTTPError as error:
            if error.code == 401:
                self.token = ''
                self.expires = 0
                raise UserError('Не удалось авторизоваться в GigaChat. Проверь ключ в настройках сервиса.') from None
            if error.code in (402, 403, 429):
                raise UserError('GigaChat отклонил запрос. Проверь доступную квоту и попробуй позже.') from None
            raise UserError('GigaChat временно недоступен. Попробуй позже.') from None
        except OSError:
            raise UserError('GigaChat не ответил вовремя. Текст остался в поле — попробуй позже.') from None

    def generate(self, model, text):
        return generate_verified(model, text, transport=self.request)
