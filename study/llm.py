import json
import math
import urllib.request
from . import prompts
from .content import UserError, chunks

def obj(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}

STRING = {"type": "string"}
STRINGS = {"type": "array", "items": STRING}
SUMMARY_SCHEMA = obj({"topic": STRING, "sections": {"type": "array", "items": obj({"title": STRING, "items": STRINGS})}})
MC_SCHEMA = obj({"id": STRING, "type": {"type": "string", "enum": ["multiple_choice"]}, "topic": STRING, "question": STRING, "options": STRINGS, "correct_answer": {"type": "integer"}, "explanation": STRING})
OPEN_SCHEMA = obj({"id": STRING, "type": {"type": "string", "enum": ["open"]}, "topic": STRING, "question": STRING, "reference_answer": STRING})
QUIZ_SCHEMA = obj({"questions": {"type": "array", "items": {"anyOf": [MC_SCHEMA, OPEN_SCHEMA]}}})
GRADE_SCHEMA = obj({"correct": {"type": "boolean"}, "score": {"type": "number"}, "feedback": STRING, "missing_points": STRINGS})
WEAK_SCHEMA = obj({"weak_topics": {"type": "array", "items": obj({"topic": STRING, "mistake": STRING, "fragment": STRING})}})

def valid_string(value, max_length=3000):
    return isinstance(value, str) and 0 < len(value.strip()) <= max_length

def validate_summary(value):
    if not isinstance(value, dict) or not valid_string(value.get("topic"), 200) or not isinstance(value.get("sections"), list) or not 1 <= len(value["sections"]) <= 8:
        raise ValueError("summary")
    for section in value["sections"]:
        if not isinstance(section, dict) or not valid_string(section.get("title"), 100) or not isinstance(section.get("items"), list) or not 1 <= len(section["items"]) <= 12 or not all(valid_string(v, 1000) for v in section["items"]):
            raise ValueError("summary section")
    return value

def validate_quiz(value, mc=7, opened=3):
    questions = value.get("questions") if isinstance(value, dict) else None
    if not isinstance(questions, list) or len(questions) != mc + opened:
        raise ValueError("question count")
    ids = set()
    for i, q in enumerate(questions):
        if not isinstance(q, dict) or not all(valid_string(q.get(k), 700 if k == "question" else 100) for k in ("id", "topic", "question")) or q["id"] in ids:
            raise ValueError("question fields")
        ids.add(q["id"])
        if i < mc:
            options = q.get("options")
            if q.get("type") != "multiple_choice" or not isinstance(options, list) or len(options) != 4 or not all(valid_string(v, 100) for v in options) or len(set(options)) != 4 or type(q.get("correct_answer")) is not int or not 0 <= q["correct_answer"] < 4 or not valid_string(q.get("explanation"), 1000):
                raise ValueError("multiple choice")
        elif q.get("type") != "open" or not valid_string(q.get("reference_answer"), 1500):
            raise ValueError("open question")
    return questions

def validate_grade(value):
    if not isinstance(value, dict) or type(value.get("score")) not in (int, float) or not math.isfinite(value["score"]) or not 0 <= value["score"] <= 1 or type(value.get("correct")) is not bool or value["correct"] != (value["score"] >= .8) or not valid_string(value.get("feedback"), 2000) or not isinstance(value.get("missing_points"), list) or not all(valid_string(v) for v in value["missing_points"]):
        raise ValueError("grade")
    return value

class OpenAI:
    def __init__(self, key, model="gpt-4o-mini"):
        self.key, self.model = key, model

    def call(self, instruction, data, schema, validate):
        if not self.key:
            raise UserError("Для анализа своего материала подключи ключ OpenAI в .env. Пока можно пройти демонстрацию на готовом примере.")
        for attempt in range(2):
            payload = {"model": self.model, "messages": [{"role": "system", "content": prompts.SYSTEM}, {"role": "user", "content": instruction + "\nДанные:\n" + json.dumps(data, ensure_ascii=False)}], "response_format": {"type": "json_schema", "json_schema": {"name": "study_response", "strict": True, "schema": schema}}}
            req = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=json.dumps(payload).encode(), headers={"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=90) as response:
                    body = json.load(response)
                message = body["choices"][0]["message"]
                if message.get("refusal"):
                    raise UserError("Не удалось обработать этот материал. Попробуй отправить другой учебный фрагмент.")
                return validate(json.loads(message["content"]))
            except (ValueError, KeyError, IndexError, TypeError):
                if attempt == 0:
                    continue
                raise UserError("Не удалось получить корректный ответ. Попробуй ещё раз — текущая сессия сохранена.") from None
            except UserError:
                raise
            except Exception:
                raise UserError("Сервис анализа сейчас недоступен. Попробуй ещё раз чуть позже — текущая сессия сохранена.") from None

    def summary(self, text):
        parts = chunks(text)
        if len(parts) == 1:
            return self.call(prompts.SUMMARY, {"material": text}, SUMMARY_SCHEMA, validate_summary)
        summaries = [self.call(prompts.SUMMARY, {"material": part}, SUMMARY_SCHEMA, validate_summary) for part in parts]
        return self.call(prompts.SUMMARY + " Объедини конспекты частей без потери важных пунктов.", {"parts": summaries}, SUMMARY_SCHEMA, validate_summary)

    def quiz(self, text):
        parts = chunks(text)
        if len(parts) == 1:
            return self.call(prompts.QUIZ, {"material": text}, QUIZ_SCHEMA, validate_quiz)
        # Generate from original chunks, not from a lossy summary. Spread 10 questions.
        count = min(7, len(parts))
        questions = []
        for i in range(count):
            start = i * len(parts) // count
            stop = (i + 1) * len(parts) // count
            mc = 7 // count + (i < 7 % count)
            opened = 3 // count + (i < 3 % count)
            instruction = f"Создай {mc} multiple_choice с 4 вариантами и {opened} open. Сначала варианты, потом открытые. correct_answer индекс 0..3. Все поля по схеме. Варианты до 100 символов. Только по этим исходным частям."
            questions.extend(self.call(instruction, {"material": parts[start:stop]}, QUIZ_SCHEMA, lambda v: validate_quiz(v, mc, opened)))
        questions.sort(key=lambda q: q["type"] != "multiple_choice")
        for i, q in enumerate(questions):
            q["id"] = str(i + 1)
        return validate_quiz({"questions": questions})

    def grade(self, text, question, answer):
        return self.call(prompts.GRADE, {"material": text, "question": question, "student_answer": answer}, GRADE_SCHEMA, validate_grade)

    def weak(self, text, errors):
        def validate(value):
            topics = value.get("weak_topics") if isinstance(value, dict) else None
            allowed = {e["question"]["topic"] for e in errors}
            if not isinstance(topics, list) or len(topics) > 3:
                raise ValueError("weak topics")
            if any(not isinstance(v, dict) or v.get("topic") not in allowed or not all(valid_string(v.get(k), 1000) for k in ("topic", "mistake", "fragment")) or v["fragment"] not in text for v in topics):
                raise ValueError("weak evidence")
            if errors and not topics:
                raise ValueError("missing weak topics")
            return topics
        return self.call(prompts.WEAK, {"material": text, "errors": errors}, WEAK_SCHEMA, validate)
