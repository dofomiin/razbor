import importlib.util
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from study.mobile import Sessions,Generator

class APITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec=importlib.util.spec_from_file_location('mobile_server',Path(__file__).resolve().parents[1]/'server.py')
        cls.app=importlib.util.module_from_spec(spec);spec.loader.exec_module(cls.app)
        cls.app.sessions=Sessions(Generator(''))
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),cls.app.Handler)
        cls.base=f'http://127.0.0.1:{cls.server.server_address[1]}'
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
    @classmethod
    def tearDownClass(cls):cls.server.shutdown();cls.server.server_close();cls.thread.join()
    def setUp(self):self.client=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    def req(self,path,data=None,headers=None):
        req=urllib.request.Request(self.base+path,data=json.dumps(data).encode() if data is not None else None,headers={'Origin':self.base,'Content-Type':'application/json',**(headers or {})})
        try:
            with self.client.open(req,timeout=5) as r:return r.status,r.read(),r.headers
        except urllib.error.HTTPError as r:return r.code,r.read(),r.headers
    def test_complete_http_flow_and_cookie(self):
        code,body,headers=self.req('/api/session');self.assertEqual(code,200)
        self.assertIn('HttpOnly',headers['Set-Cookie']);self.assertIn('SameSite=Strict',headers['Set-Cookie'])
        v=json.loads(self.req('/api/quiz',{'sample':True})[1])
        for i,option in enumerate([0,1,0,3,0]):
            code,body,_=self.req('/api/answer',{'quiz_id':v['quiz_id'],'index':i,'option':option});self.assertEqual(code,200);v=json.loads(body)
        self.assertEqual(v['result']['score'],4)
        self.assertEqual(json.loads(self.req('/api/session')[1])['status'],'RESULT')
        self.assertEqual(json.loads(self.req('/api/reset',{})[1])['status'],'INPUT')
    def test_security_and_removed_endpoints(self):
        self.assertEqual(self.req('/api/quiz',{'sample':True},{'Origin':'http://outside.invalid'})[0],403)
        self.assertEqual(self.req('/',headers={'Host':'outside.invalid'})[0],403)
        for path in ['/.env','/data/study.db','/server.py']:self.assertEqual(self.req(path)[0],404)
        self.assertEqual(self.req('/api/turn',{'text':'/start'})[0],404)
        self.assertEqual(self.req('/api/quiz',{'file':{'name':'x.pdf'}})[0],400)
        self.assertEqual(self.req('/api/quiz',{'text':'short'})[0],400)

    def test_public_https_origin_and_secure_cookie(self):
        with patch.object(self.app, 'public_origin', 'https://razbor-test.onrender.com'), patch.object(self.app, 'public_host', 'razbor-test.onrender.com'):
            headers={'Host':'razbor-test.onrender.com','Origin':'https://razbor-test.onrender.com'}
            code,_,response=self.req('/api/session',headers=headers)
            self.assertEqual(code,200)
            self.assertIn('Secure',response['Set-Cookie'])
            self.assertEqual(self.req('/api/quiz',{'sample':True},headers)[0],200)
            self.assertEqual(self.req('/api/quiz',{'sample':True},{**headers,'Origin':'https://other.invalid'})[0],403)
            self.assertEqual(self.req('/api/quiz',{'sample':True},{**headers,'Host':'other.invalid'})[0],403)
            self.assertEqual(self.req('/api/health',headers=headers)[0],200)

if __name__=='__main__':unittest.main()
