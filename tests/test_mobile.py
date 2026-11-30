import copy
import io
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch
from study.content import UserError
from study.demo import MATERIAL
from study.definitions import EXAMPLE
from study.mobile import Generator, Sessions, demo_quiz, normalize, validate, model_questions, TTL

class MobileTests(unittest.TestCase):
    def setUp(self):
        self.generator=Mock(mode='openai',ready=True);self.generator.generate.return_value=demo_quiz()
        self.sessions=Sessions(self.generator)

    def complete(self,wrong=False):
        view=self.sessions.create('a',text=MATERIAL)
        for i,q in enumerate(demo_quiz()):
            view=self.sessions.answer('a',view['quiz_id'],i,(q['correct_answer']+int(wrong and i==2))%4)
        return view

    def test_four_of_five_evidence_and_one_call(self):
        view=self.complete(True)
        self.assertEqual(view['result']['score'],4)
        self.assertEqual(len(view['result']['errors']),1)
        self.assertIn(view['result']['errors'][0]['source_quote'],MATERIAL)
        self.generator.generate.assert_called_once_with(MATERIAL)

    def test_five_of_five(self):
        view=self.complete()
        self.assertEqual(view['result']['score'],5);self.assertEqual(view['result']['errors'],[])

    def test_demo_uses_no_llm_and_does_not_leak_answers(self):
        view=self.sessions.create('a',sample=True)
        self.generator.generate.assert_not_called()
        for i in range(4):
            serialized=json.dumps(view)
            for hidden in ['correct_answer','source_quote','explanation','result']:
                self.assertNotIn('"'+hidden+'"',serialized)
            view=self.sessions.answer('a',view['quiz_id'],i,0)

    def test_duplicate_and_old_answers(self):
        v=self.sessions.create('a',sample=True)
        self.sessions.answer('a',v['quiz_id'],0,0)
        with self.assertRaises(UserError):self.sessions.answer('a',v['quiz_id'],0,0)
        self.sessions.reset('a');self.sessions.create('a',sample=True)
        with self.assertRaises(UserError):self.sessions.answer('a',v['quiz_id'],0,0)

    def test_parallel_answers_count_once(self):
        v=self.sessions.create('a',sample=True)
        def answer(_):
            try:self.sessions.answer('a',v['quiz_id'],0,0);return True
            except UserError:return False
        with ThreadPoolExecutor(2) as pool:self.assertEqual(sum(pool.map(answer,range(2))),1)

    def test_parallel_generation_no_extra_call(self):
        entered=threading.Event();release=threading.Event()
        def generate(text):entered.set();release.wait(3);return demo_quiz()
        self.generator.generate.side_effect=generate
        with ThreadPoolExecutor(2) as pool:
            future=pool.submit(self.sessions.create,'a',MATERIAL)
            self.assertTrue(entered.wait(2))
            self.assertEqual(self.sessions.view('a')['status'],'GENERATING')
            with self.assertRaises(UserError):self.sessions.create('a',text=MATERIAL)
            with self.assertRaises(UserError):self.sessions.reset('a')
            release.set();future.result()
        self.generator.generate.assert_called_once()

    def test_reset_isolation_and_expiry(self):
        now=[0];sessions=Sessions(self.generator,clock=lambda:now[0])
        sessions.create('a',sample=True)
        self.assertEqual(sessions.view('b')['status'],'INPUT')
        now[0]=TTL+1
        self.assertEqual(sessions.view('a')['status'],'INPUT')
        sessions.create('a',sample=True);sessions.reset('a')
        self.assertEqual(sessions.view('a')['status'],'INPUT')

    def test_text_limits_and_invalid_answers(self):
        for text in ['',42,'word '*50,'word '*1300]:
            with self.subTest(text=str(text)[:15]),self.assertRaises(UserError):normalize(text)
        v=self.sessions.create('a',sample=True)
        for option in [True,-1,4,'0']:
            with self.assertRaises(UserError):self.sessions.answer('a',v['quiz_id'],0,option)

    def test_bad_json_contracts(self):
        for mutate in [lambda q:q.pop(),lambda q:q[0].update(correct_answer=True),lambda q:q[0].update(source_quote='made up quote'),lambda q:q[0].update(options=['a']*4),lambda q:q[1].update(question=q[0]['question'])]:
            q=demo_quiz();mutate(q)
            with self.assertRaises(ValueError):validate({'questions':q},MATERIAL)

    def test_generator_invalid_json_no_retry(self):
        response=io.BytesIO(json.dumps({'choices':[{'message':{'content':'no-json'}}]}).encode())
        with patch('urllib.request.urlopen',return_value=response) as request:
            with self.assertRaises(UserError):Generator('test').generate(MATERIAL)
            request.assert_called_once()

    def test_model_answer_is_resolved_from_text_not_index(self):
        q=demo_quiz()
        # Use extractive wording for this question's reference answer.
        q[1]['options'][1]='поглощающий свет'
        expected=[v['correct_answer'] for v in q]
        for v in q:v['correct_answer']=v['options'][v['correct_answer']]
        resolved=model_questions({'questions':q},MATERIAL)
        self.assertEqual([v['correct_answer'] for v in resolved],expected)
        q[2]['correct_answer']=q[2]['options'][0]
        with self.assertRaises(ValueError):model_questions({'questions':q},MATERIAL)

    def test_successful_real_contract_single_http_call(self):
        q=demo_quiz();q[1]['options'][1]='поглощающий свет'
        for v in q:v['correct_answer']=v['options'][v['correct_answer']]
        response=io.BytesIO(json.dumps({'choices':[{'message':{'content':json.dumps({'questions':q})}}]}).encode())
        with patch('urllib.request.urlopen',return_value=response) as request:
            self.assertEqual(len(Generator('test').generate(MATERIAL)),5)
            request.assert_called_once()

    def test_filters_unsupported_candidates_without_second_call(self):
        q=demo_quiz();q[1]['options'][1]='поглощающий свет'
        for v in q:v['correct_answer']=v['options'][v['correct_answer']]
        invalid=dict(q[0],correct_answer='придуманный ответ')
        result=model_questions({'questions':[invalid]+q},MATERIAL)
        self.assertEqual(len(result),5)

    def test_assembles_three_distractors_and_answer(self):
        q=demo_quiz();q[1]['options'][1]='поглощающий свет'
        correct=[]
        for v in q:
            answer=v['options'].pop(v['correct_answer']);correct.append(answer);v['correct_answer']=answer
        result=model_questions({'questions':q},MATERIAL)
        self.assertTrue(all(len(v['options'])==4 for v in result))
        self.assertEqual([v['options'][v['correct_answer']] for v in result],correct)

    def test_generation_failure_recovers_without_partial_quiz(self):
        self.generator.generate.side_effect=UserError('Unavailable')
        with self.assertRaises(UserError):self.sessions.create('a',text=MATERIAL)
        self.assertEqual(self.sessions.view('a')['status'],'INPUT')
        self.generator.generate.assert_called_once()

    def test_no_key_requires_honest_demo(self):
        sessions=Sessions(Generator(''))
        with self.assertRaises(UserError):sessions.create('a',text=MATERIAL)
        self.assertEqual(sessions.create('a',sample=True)['status'],'QUESTION')

    def test_rules_generate_grounded_questions_without_http(self):
        with patch('urllib.request.build_opener') as build, patch('urllib.request.urlopen') as urlopen:
            questions=Generator('ignored-key',mode='rules').generate(EXAMPLE)
            self.assertEqual(len(questions),5)
            for q in questions:
                self.assertIn(q['source_quote'],EXAMPLE)
                self.assertTrue(q['source_quote'].startswith(q['options'][q['correct_answer']]+' — '))
                self.assertEqual(len(set(q['options'])),4)
            with self.assertRaisesRegex(UserError,'пять разных'):
                Generator(mode='rules').generate(MATERIAL)
            build.assert_not_called()
            urlopen.assert_not_called()

    def test_ollama_uses_only_loopback_and_keeps_one_request(self):
        q=demo_quiz();q[1]['options'][1]='поглощающий свет'
        for v in q:v['correct_answer']=v['options'].pop(v['correct_answer'])
        response=io.BytesIO(json.dumps({'message':{'content':json.dumps({'questions':q})},'done_reason':'stop'}).encode())
        with patch('urllib.request.build_opener') as build, patch('urllib.request.urlopen') as remote:
            local=build.return_value.open
            local.return_value=response
            self.assertEqual(len(Generator('ignored-key','qwen3:4b',mode='ollama').generate(MATERIAL)),5)
            local.assert_called_once()
            remote.assert_not_called()
            req=local.call_args.args[0]
            self.assertEqual(req.full_url,'http://127.0.0.1:11434/api/chat')
            self.assertIsNone(req.get_header('Authorization'))
            self.assertFalse(json.loads(req.data)['think'])

    def test_ollama_unavailable_has_no_paid_fallback(self):
        with patch('urllib.request.build_opener') as build, patch('urllib.request.urlopen') as remote:
            build.return_value.open.side_effect=OSError()
            sessions=Sessions(Generator('ignored-key','qwen3:4b',mode='ollama'))
            with self.assertRaisesRegex(UserError,'Ollama недоступна'):
                sessions.create('a',text=MATERIAL)
            self.assertEqual(sessions.view('a')['status'],'INPUT')
            remote.assert_not_called()

if __name__=='__main__':unittest.main()
