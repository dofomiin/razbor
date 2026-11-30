import copy
import io
import json
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from study import demo
from study.content import UserError, chunks, extract, normalize
from study.engine import Engine
from study.llm import OpenAI, validate_grade, validate_quiz, validate_summary
from study.storage import Repository
from study.telegram import Telegram

class FixtureLLM:
    key = "test-placeholder"
    def summary(self, text): return copy.deepcopy(demo.SUMMARY)
    def quiz(self, text): return demo.quiz()
    def grade(self, text, question, answer): return demo.grade(question, answer)
    def weak(self, text, errors): raise UserError("Unavailable")

def docx(text):
    output = io.BytesIO()
    xml = '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>' + text + '</w:t></w:r></w:p></w:body></w:document>'
    with zipfile.ZipFile(output, "w") as z:
        z.writestr("word/document.xml", xml)
    return output.getvalue()

def text_pdf(text):
    # Small valid PDF fixture with a real text layer, no renderer dependency.
    stream = f'BT /F1 12 Tf 30 700 Td ({text}) Tj ET'.encode()
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>', b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>', b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>', b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream']
    result, offsets = b'%PDF-1.4\n', [0]
    for i, value in enumerate(objects, 1):
        offsets.append(len(result))
        result += f'{i} 0 obj\n'.encode() + value + b'\nendobj\n'
    xref = len(result)
    result += b'xref\n0 6\n0000000000 65535 f \n' + b''.join(f'{offset:010d} 00000 n \n'.encode() for offset in offsets[1:])
    return result + f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF'.encode()

class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Repository(Path(self.temp.name) / "state.db")
        self.engine = Engine(self.repo, FixtureLLM())
        self.user = "test:1"

    def tearDown(self): self.temp.cleanup()
    def state(self): return self.engine.state(self.user)
    def callback(self, text):
        state = self.state()
        return next(b["callback_data"] for b in state["history"][-1]["buttons"] if b["text"] == text)
    def start_quiz(self):
        self.engine.turn(self.user, sample=True)
        self.engine.turn(self.user, callback=self.callback("Начать тест"))

    def answer(self, wrong=False):
        state = self.state()
        q = state["quiz"][state["current_question"]]
        if q["type"] == "multiple_choice":
            selected = (q["correct_answer"] + bool(wrong)) % 4
            value = state["history"][-1]["buttons"][selected]["callback_data"]
            return self.engine.turn(self.user, callback=value)
        return self.engine.turn(self.user, text="не знаю" if wrong else q["reference_answer"], expected=self.engine.answer_token(self.user))

    def test_full_ten_question_flow_and_retry(self):
        self.start_quiz()
        for i in range(10): self.answer(wrong=i in (2,7))
        state = self.state()
        self.assertEqual(state["status"], "QUIZ_FINISHED")
        self.assertEqual(state["result"]["score"], 8)
        self.assertEqual(len(state["result"]["weak_topics"]), 2)
        self.engine.turn(self.user, callback=self.callback("Повторить ошибки"))
        self.assertEqual(len(self.state()["quiz"]), 2)
        self.answer(); self.answer()
        self.assertEqual(self.state()["result"]["score"], 2)
        self.assertEqual(self.state()["result"]["weak_topics"], [])
        self.engine.turn(self.user, callback=self.callback("Новый тест"))
        self.assertEqual(len(self.state()["quiz"]), 10)

    def test_reset_clears_material_and_rejects_old_buttons(self):
        self.start_quiz()
        old = self.state()["history"][-1]["buttons"][0]["callback_data"]
        self.engine.turn(self.user, text="/reset")
        self.assertNotIn("original_text", self.state())
        self.assertEqual(self.state()["status"], "WAITING_MATERIAL")
        self.assertEqual(self.engine.turn(self.user, callback=old)[0]["kind"], "error")

    def test_duplicate_button_cannot_advance_twice(self):
        self.start_quiz()
        old = self.state()["history"][-1]["buttons"][0]["callback_data"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.engine.turn(self.user, callback=old), range(2)))
        self.assertEqual(self.state()["current_question"], 1)
        self.assertEqual(len(self.state()["answers"]), 1)
        self.assertEqual(sum(r[0]["kind"] == "error" for r in results), 1)

    def test_old_start_button_invalid_after_start(self):
        self.engine.turn(self.user, sample=True)
        old = self.callback("Начать тест")
        self.engine.turn(self.user, callback=old)
        self.assertEqual(self.engine.turn(self.user, callback=old)[0]["kind"], "error")

    def test_material_during_test_keeps_answers(self):
        self.start_quiz(); self.answer()
        result = self.engine.turn(self.user, file={"name":"new.docx", "data":docx(demo.MATERIAL)})
        self.assertEqual(result[0]["kind"], "error")
        self.assertEqual(len(self.state()["answers"]), 1)

    def test_open_question_token_rejects_duplicate(self):
        self.start_quiz()
        for _ in range(7): self.answer()
        expected = self.engine.answer_token(self.user)
        self.engine.turn(self.user, text="АТФ и НАДФ", expected=expected)
        result = self.engine.turn(self.user, text="АТФ и НАДФ", expected=expected)
        self.assertEqual(result[0]["kind"], "error")
        self.assertEqual(self.state()["current_question"], 8)

    def test_public_view_does_not_leak_answers(self):
        self.start_quiz()
        public = json.dumps(self.engine.public(self.user))
        self.assertNotIn("correct_answer", public)
        self.assertNotIn("reference_answer", public)
        self.assertNotIn("original_text", public)

    def test_users_are_isolated_and_session_persists(self):
        self.start_quiz(); self.answer()
        self.engine.turn("test:2", text="/start")
        self.assertEqual(self.engine.state("test:2")["status"], "WAITING_MATERIAL")
        restarted = Engine(Repository(self.repo.path), FixtureLLM())
        self.assertEqual(restarted.state(self.user)["current_question"], 1)

    def test_processing_recovered_on_restart(self):
        self.start_quiz()
        self.engine.processing(self.user, self.state())
        restarted = Engine(Repository(self.repo.path), FixtureLLM())
        self.assertEqual(restarted.state(self.user)["status"], "QUIZ_ACTIVE")

    def test_llm_failure_does_not_replace_material_or_advance(self):
        self.engine.turn(self.user, text=demo.MATERIAL)
        original = self.state()["session_id"]
        with patch.object(self.engine.llm, "summary", side_effect=UserError("Unavailable")):
            self.engine.turn(self.user, text=demo.MATERIAL + " Новый текст.")
        self.assertEqual(self.state()["session_id"], original)
        self.engine.turn(self.user, callback=self.callback("Начать тест") if self.state()["history"][-1]["buttons"] else self.state()["history"][-2]["buttons"][0]["callback_data"])
        for _ in range(7): self.answer()
        with patch.object(self.engine.llm, "grade", side_effect=UserError("Unavailable")):
            self.answer()
        self.assertEqual(self.state()["status"], "QUIZ_ACTIVE")
        self.assertEqual(self.state()["current_question"], 7)

    def test_missing_key_is_honest_and_demo_available(self):
        self.engine.llm = OpenAI("")
        result = self.engine.turn(self.user, text=demo.MATERIAL)
        self.assertEqual(result[0]["kind"], "error")
        self.assertEqual(self.state()["status"], "WAITING_MATERIAL")
        self.engine.turn(self.user, sample=True)
        self.assertEqual(self.state()["status"], "READY")

    def test_telegram_deduplicates_updates_and_ignores_groups(self):
        bot = Telegram("", self.engine)
        event = {"update_id": 10, "message": {"chat": {"id":123,"type":"private"},"from":{"id":123},"text":"/start"}}
        first = bot.process(event)
        self.assertEqual(bot.process(event), first)
        self.assertEqual(len(self.engine.state("telegram:123:123")["history"]), 1)
        event["update_id"] = 11; event["message"]["chat"]["type"] = "group"
        self.assertEqual(bot.process(event), [])

    def test_result_weak_llm_failure_still_finishes(self):
        self.engine.turn(self.user, text=demo.MATERIAL)
        self.engine.turn(self.user, callback=self.callback("Начать тест"))
        for i in range(10): self.answer(wrong=i == 0)
        self.assertEqual(self.state()["status"], "QUIZ_FINISHED")
        self.assertTrue(self.state()["result"]["note"])

class ContentTests(unittest.TestCase):
    def test_docx_and_pdf_text(self):
        text, kind = extract(docx(demo.MATERIAL), "lecture.DOCX")
        self.assertIn("Фотосинтез", text); self.assertEqual(kind, "docx")
        text, kind = extract(text_pdf("Photosynthesis converts water and carbon dioxide into organic material using light energy. Chloroplasts contain chlorophyll which absorbs light."), "lecture.pdf")
        self.assertIn("Photosynthesis", text); self.assertEqual(kind,"pdf")

    def test_empty_corrupt_unsupported_and_short(self):
        for data, name in [(b'bad', 'bad.docx'),(b'bad','bad.pdf'),(b'bad','bad.xlsx'),(docx(''),'empty.docx')]:
            with self.subTest(name=name), self.assertRaises(UserError): extract(data,name)
        for text in ('', 'Привет', 'а' * 110):
            with self.assertRaises(UserError): normalize(text)

    def test_scanned_pdf_has_explicit_error(self):
        from pypdf import PdfWriter
        writer=PdfWriter(); writer.add_blank_page(width=100,height=100)
        output=io.BytesIO(); writer.write(output)
        with self.assertRaisesRegex(UserError,"сканов"): extract(output.getvalue(),'scan.pdf')

    def test_docx_entities_rejected_and_size_limits(self):
        output=io.BytesIO()
        with zipfile.ZipFile(output,'w') as z:
            z.writestr('word/document.xml','<!DOCTYPE x [<!ENTITY x SYSTEM "file:///private">]><x/>')
        with self.assertRaises(UserError): extract(output.getvalue(),'entity.docx')
        with self.assertRaises(UserError): extract(b'x' * (10 * 1024 * 1024 + 1),'large.docx')
        with self.assertRaises(UserError): normalize('word ' * 25000)

    def test_chunking_preserves_text_and_limits(self):
        text = ('Первый абзац. Второе предложение.\n\n' * 120).strip()
        parts = chunks(text,200)
        self.assertTrue(all(len(part)<=200 for part in parts))
        self.assertEqual(' '.join(' '.join(parts).split()), ' '.join(text.split()))
        self.assertEqual(''.join(chunks('x'*501,200)), 'x'*501)

class ContractTests(unittest.TestCase):
    def test_quiz_contract_rejects_bad_answers_and_counts(self):
        self.assertEqual(len(validate_quiz({'questions':demo.quiz()})),10)
        mutations=[lambda q:q.pop(),lambda q:q[0].update(correct_answer=True),lambda q:q[0].update(correct_answer=4),lambda q:q[0].update(options=['a']*4),lambda q:q[1].update(id='1'),lambda q:q[9].update(type='multiple_choice')]
        for mutation in mutations:
            questions=demo.quiz();mutation(questions)
            with self.assertRaises(ValueError):validate_quiz({'questions':questions})

    def test_grade_and_summary_contracts(self):
        validate_summary(demo.SUMMARY)
        for score in (-.1,1.1,float('nan'),True):
            with self.assertRaises(ValueError):validate_grade({'score':score,'correct':True,'feedback':'test','missing_points':[]})
        with self.assertRaises(ValueError):validate_summary({'topic':'topic','sections':[]})

    def test_openai_invalid_json_retried_then_user_error(self):
        def response(*args,**kwargs):
            return io.BytesIO(json.dumps({'choices':[{'message':{'content':'invalid-json'}}]}).encode())
        model=OpenAI('not-a-real-key')
        with patch('urllib.request.urlopen',side_effect=response) as request:
            with self.assertRaises(UserError):model.summary(demo.MATERIAL)
            self.assertEqual(request.call_count,2)

    def test_openai_connection_error_is_not_exposed(self):
        with patch('urllib.request.urlopen',side_effect=RuntimeError('SECRET-URL')):
            with self.assertRaises(UserError) as raised:OpenAI('test').summary(demo.MATERIAL)
            self.assertNotIn('SECRET',str(raised.exception))

    def test_weak_topic_requires_source_evidence(self):
        model=OpenAI('test')
        errors=[{'question':demo.quiz()[0],'answer':{'score':0}}]
        value={'weak_topics':[{'topic':demo.QUIZ[0]['topic'],'mistake':'Ошибка','fragment':'Придуманный фрагмент'}]}
        def response(*args,**kwargs):return io.BytesIO(json.dumps({'choices':[{'message':{'content':json.dumps(value)}}]}).encode())
        with patch('urllib.request.urlopen',side_effect=response):
            with self.assertRaises(UserError):model.weak(demo.MATERIAL,errors)

if __name__ == '__main__': unittest.main()
