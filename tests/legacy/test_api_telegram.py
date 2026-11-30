import base64
import importlib.util
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from study.storage import Repository
from study.telegram import Telegram

ROOT = Path(__file__).resolve().parents[1]

class APITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.env_patch = patch.dict(os.environ, {'AUTOMATION_SECRET':'test-automation-secret'})
        cls.env_patch.start()
        # Import the actual handler while redirecting database creation to disposable data.
        original_repo = Repository
        with patch('study.storage.Repository', side_effect=lambda _:original_repo(Path(cls.temp.name)/'state.db')):
            spec=importlib.util.spec_from_file_location('study_test_server',ROOT/'server.py')
            cls.app=importlib.util.module_from_spec(spec);spec.loader.exec_module(cls.app)
        from test_engine import FixtureLLM
        cls.app.engine.llm=FixtureLLM()
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),cls.app.Handler)
        cls.base=f'http://127.0.0.1:{cls.server.server_address[1]}'
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join()
        cls.env_patch.stop();cls.temp.cleanup()

    def setUp(self):self.client=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def request(self,path,data=None,headers=None,client=None):
        extra={'Content-Type':'application/json','Origin':self.base}
        extra.update(headers or {})
        request=urllib.request.Request(self.base+path,data=json.dumps(data).encode() if data is not None else None,headers=extra)
        try:
            with (client or self.client).open(request,timeout=10) as response:
                body=response.read();return response.status,body,response.headers
        except urllib.error.HTTPError as error:return error.code,error.read(),error.headers

    def state(self):return json.loads(self.request('/api/session')[1])

    def test_full_http_flow_and_session_isolation(self):
        self.assertEqual(self.state()['status'],'WAITING_MATERIAL')
        result=json.loads(self.request('/api/turn',{'sample':True})[1])
        callback=result['messages'][-1]['buttons'][0]['callback_data']
        result=json.loads(self.request('/api/turn',{'callback':callback})[1])
        for i in range(7):
            q=result['messages'][-1]
            callback=q['buttons'][[0,1,2,3,0,1,2][i]]['callback_data']
            result=json.loads(self.request('/api/turn',{'callback':callback})[1])
        for text in ['АТФ и НАДФ','Углекислый газ, вода и свет','Органические вещества и кислород']:
            result=json.loads(self.request('/api/turn',{'text':text,'expected':result['answer_token']})[1])
        self.assertEqual(result['status'],'QUIZ_FINISHED')
        self.assertEqual(result['messages'][-1]['data']['score'],10)
        other=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        self.assertEqual(json.loads(self.request('/api/session',client=other)[1])['status'],'WAITING_MATERIAL')

    def test_origin_host_and_secret_guards(self):
        self.assertEqual(self.request('/api/turn',{'sample':True},{'Origin':'https://outside.invalid'})[0],403)
        self.assertEqual(self.request('/api/turn',{'sample':True},{'Host':'outside.invalid'})[0],403)
        self.assertEqual(self.request('/api/automation/turn',{'update_id':1})[0],401)
        event={'update_id':1234,'message':{'chat':{'id':999,'type':'private'},'from':{'id':999},'text':'/start'}}
        code,body,_=self.request('/api/automation/turn',event,{'X-Study-Secret':'test-automation-secret','Origin':'http://other'})
        self.assertEqual(code,200);self.assertEqual(json.loads(body)['messages'][0]['chat_id'],999)

    def test_cookie_flags_and_static_no_traversal(self):
        code,body,headers=self.request('/api/session')
        self.assertEqual(code,200)
        self.assertIn('HttpOnly',headers['Set-Cookie']);self.assertIn('SameSite=Strict',headers['Set-Cookie'])
        for path in ['/../.env','/.env','/server.py','/data/study.db']:
            self.assertEqual(self.request(path)[0],404)

    def test_file_upload_and_invalid_requests(self):
        from test_engine import docx
        from study import demo
        self.state()
        file={'name':'lecture.docx','base64':base64.b64encode(docx(demo.MATERIAL)).decode()}
        result=json.loads(self.request('/api/turn',{'file':file})[1]);self.assertEqual(result['status'],'READY')
        self.assertEqual(self.request('/api/turn',{'file':{'name':'x','base64':'%%%'}})[0],400)
        self.assertEqual(self.request('/api/turn',{'user_id':'another','sample':True})[0],400)
        self.assertEqual(self.request('/api/turn',{'sample':True,'text':'also text'})[0],400)

if __name__=='__main__':unittest.main()
