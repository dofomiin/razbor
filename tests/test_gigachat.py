import json
import time
import unittest
import urllib.error
from unittest.mock import patch

from study.content import UserError
from study.gigachat import GigaChatClient


class GigaChatTests(unittest.TestCase):
    def test_oauth_is_reused_and_schema_is_sent(self):
        client = GigaChatClient('test-key')
        reply = {'choices': [{'finish_reason': 'stop', 'message': {'content': '{"ok":true}'}}]}
        with patch.object(client, 'post', side_effect=[
            {'access_token': 'test-token', 'expires_at': (time.time() + 1800) * 1000}, reply, reply,
        ]) as post:
            for _ in range(2):
                self.assertEqual(client.request(None, 'GigaChat-2', 'system', {}, {'type': 'object'}, time.monotonic()+10, 500), {'ok': True})
            self.assertEqual(post.call_count, 3)
            payload = json.loads(post.call_args.args[1])
            self.assertEqual(payload['response_format'], {'type': 'json_schema', 'schema': {'type': 'object'}, 'strict': True})
            self.assertEqual(post.call_args_list[0].args[2]['Authorization'], 'Basic test-key')

    def test_errors_hide_credentials_and_clear_expired_token(self):
        client = GigaChatClient('test-key')
        client.token, client.expires = 'test-token', time.time()+1800
        with patch.object(client, 'post', side_effect=urllib.error.HTTPError('url', 401, 'test-key', {}, None)):
            with self.assertRaises(UserError) as error:
                client.request(None, 'GigaChat-2', '', {}, {}, time.monotonic()+10, 500)
        self.assertNotIn('test-key', str(error.exception))
        self.assertEqual(client.token, '')

    def test_timeout_is_actionable(self):
        client = GigaChatClient('test-key')
        with patch.object(client, 'post', side_effect=TimeoutError):
            with self.assertRaisesRegex(UserError, 'GigaChat не ответил'):
                client.request(None, 'GigaChat-2', '', {}, {}, time.monotonic()+10, 500)
