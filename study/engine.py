import copy
import secrets
from collections import defaultdict
from datetime import datetime, timezone
from . import demo
from .content import UserError, extract, normalize

WELCOME = "Привет! Я помогу разобраться с учебным материалом и проверить твои знания. Отправь текст, DOCX или текстовый PDF. Я подготовлю конспект и предложу пройти тест."

def token():
    return secrets.token_hex(4)

def message(text, kind="text", data=None, buttons=None):
    return {"role": "assistant", "text": text, "kind": kind, "data": data, "buttons": buttons or []}

def summary_text(summary):
    parts = [summary["topic"]]
    for section in summary["sections"]:
        parts.append(section["title"] + "\n" + "\n".join("• " + item for item in section["items"]))
    return "\n\n".join(parts)

class Engine:
    def __init__(self, repo, llm):
        self.repo, self.llm = repo, llm

    def new_state(self, identity):
        return {"user_id": identity, "chat_id": identity, "session_id": token(), "status": "WAITING_MATERIAL", "created_at": datetime.now(timezone.utc).isoformat(), "history": [], "answers": [], "quiz": [], "current_question": 0, "demo": False}

    def state(self, identity):
        return self.repo.get(identity) or self.new_state(identity)

    def public(self, identity):
        state = self.state(identity)
        return {"status": state["status"], "topic": state.get("summary", {}).get("topic"), "source_name": state.get("source_name"), "current_question": state.get("current_question", 0), "total": len(state.get("quiz", [])), "demo": state.get("demo", False), "messages": state["history"], "llm_ready": bool(self.llm.key), "answer_token": self.answer_token(identity)}

    def button(self, state, label, action):
        return {"text": label, "callback_data": f'{state["session_id"]}:{action}'}

    def question_message(self, state):
        i = state["current_question"]
        q = state["quiz"][i]
        data = {"number": i + 1, "total": len(state["quiz"]), "topic": q["topic"], "type": q["type"], "question": q["question"]}
        buttons = []
        if q["type"] == "multiple_choice":
            buttons = [self.button(state, v, f'a:{state["quiz_id"]}:{i}:{j}') for j, v in enumerate(q["options"])]
        text = f'Вопрос {i + 1} из {len(state["quiz"])} · {q["topic"]}\n\n{q["question"]}'
        if not buttons:
            text += "\n\nОтветь своими словами."
        return message(text, "question", data, buttons)

    def processing(self, identity, state):
        pending = copy.deepcopy(state)
        pending["previous_status"] = state["status"]
        pending["status"] = "PROCESSING"
        self.repo.put(identity, pending)

    def turn(self, identity, *, text=None, callback=None, file=None, sample=False, expected=None):
        with self.repo.lock(identity):
            state = self.state(identity)
            original = copy.deepcopy(state)
            try:
                messages, user_text = self._turn(identity, state, text, callback, file, sample, expected)
            except UserError as e:
                error = message(str(e), "error")
                original["history"] = (original["history"] + [error])[-120:]
                self.repo.put(identity, original)
                return [error]
            except Exception:
                self.repo.put(identity, original)
                import logging
                logging.error("Study operation failed; session restored (details suppressed)")
                return [message("Не удалось завершить обработку. Попробуй ещё раз — текущая сессия сохранена.", "error")]
            if user_text:
                state["history"].append({"role": "user", "text": user_text, "kind": "text", "buttons": []})
            state["history"].extend(messages)
            # Bound history while preserving current learning state.
            state["history"] = state["history"][-120:]
            self.repo.put(identity, state)
            return messages

    def _turn(self, identity, state, text, callback, file, sample, expected):
        if text is not None and (not isinstance(text, str) or len(text) > 120000):
            raise UserError("Текст слишком большой или имеет неверный формат.")
        if text and text.strip().split("@")[0] in ("/start", "/reset"):
            command = text.strip().split("@")[0]
            state.clear()
            state.update(self.new_state(identity))
            response = WELCOME if command == "/start" else "Текущая сессия очищена. Отправь новый учебный материал."
            return [message(response, "welcome")], None
        if callback:
            if not isinstance(callback, str) or len(callback) > 64:
                raise UserError("Некорректная кнопка.")
            parts = callback.split(":")
            if parts[0] != state["session_id"]:
                raise UserError("Эта кнопка из предыдущей сессии. Используй кнопки последнего сообщения.")
            action = parts[1] if len(parts) > 1 else ""
            if action == "new":
                state.clear()
                state.update(self.new_state(identity))
                return [message("Отправь новый учебный материал.", "welcome")], "Новый материал"
            if action in ("quiz", "retry"):
                if state["status"] not in ("READY", "QUIZ_FINISHED"):
                    raise UserError("Тест уже начат или материал ещё не готов. Используй последнее сообщение.")
                if action == "retry":
                    errors = {a["question_id"] for a in state["answers"] if a["score"] < .8}
                    questions = [q for q in state["quiz"] if q["id"] in errors]
                    if not questions:
                        raise UserError("Ошибок нет. Можно пройти новый тест.")
                else:
                    self.processing(identity, state)
                    questions = demo.quiz() if state["demo"] else self.llm.quiz(state["original_text"])
                state.update(quiz=questions, quiz_id=token(), answers=[], current_question=0, status="QUIZ_ACTIVE", result=None)
                state["session_id"] = token()
                return [self.question_message(state)], "Повторить ошибки" if action == "retry" else "Начать тест"
            if action == "a":
                if len(parts) != 5 or state["status"] != "QUIZ_ACTIVE" or parts[2] != state.get("quiz_id") or parts[3] != str(state["current_question"]):
                    raise UserError("Этот вопрос уже закрыт. Ответь на текущий вопрос.")
                q = state["quiz"][state["current_question"]]
                if q["type"] != "multiple_choice" or parts[4] not in ("0", "1", "2", "3"):
                    raise UserError("Выбери один из предложенных вариантов.")
                selected = int(parts[4])
                correct = selected == q["correct_answer"]
                grade = {"correct": correct, "score": 1 if correct else 0, "feedback": q["explanation"], "missing_points": []}
                return self.accept(identity, state, q, q["options"][selected], grade), q["options"][selected]
            raise UserError("Кнопка недоступна. Используй последнее сообщение.")
        if state["status"] == "QUIZ_ACTIVE":
            if file or sample:
                raise UserError("Сейчас идёт тест. Заверши его или отправь /reset перед новым материалом.")
            q = state["quiz"][state["current_question"]]
            if q["type"] != "open":
                raise UserError("Выбери вариант кнопкой под вопросом.")
            if expected and expected != f'{state["quiz_id"]}:{state["current_question"]}':
                raise UserError("Этот вопрос уже закрыт. Ответь на текущий вопрос.")
            if not text or not text.strip() or len(text) > 4000:
                raise UserError("Напиши ответ своими словами — до 4000 символов.")
            self.processing(identity, state)
            grade = demo.grade(q, text) if state["demo"] else self.llm.grade(state["original_text"], q, text)
            return self.accept(identity, state, q, text.strip(), grade), text.strip()
        if sample:
            material, source, name = demo.MATERIAL, "demo", "Фотосинтез · учебный пример"
        elif file:
            material, source = extract(file["data"], file["name"])
            name = file["name"]
        elif text:
            material, source, name = normalize(text), "telegram_text", "Текстовое сообщение"
        else:
            raise UserError("Отправь учебный материал или выбери демонстрацию.")
        self.processing(identity, state)
        summary = copy.deepcopy(demo.SUMMARY) if sample else self.llm.summary(material)
        # Only replace a previous session after successful analysis.
        state.clear()
        state.update(self.new_state(identity))
        state.update(original_text=material, source_type=source, source_name=name, summary=summary, status="READY", demo=bool(sample))
        buttons = [self.button(state, "Начать тест", "quiz"), self.button(state, "Новый материал", "new")]
        return [message(summary_text(summary), "summary", summary, buttons)], name if file or sample else text

    def accept(self, identity, state, q, answer, grade):
        state["answers"].append(dict(question_id=q["id"], topic=q["topic"], answer=answer, **grade))
        state["current_question"] += 1
        state["status"] = "QUIZ_ACTIVE"
        feedback = message(("Верно. " if grade["correct"] else "Стоит повторить. ") + grade["feedback"], "feedback", {"correct": grade["correct"], "score": grade["score"]})
        if state["current_question"] < len(state["quiz"]):
            return [feedback, self.question_message(state)]
        errors = [{"question": question, "answer": item} for question, item in zip(state["quiz"], state["answers"]) if item["score"] < .8]
        weak = self.fallback_weak(state, errors)
        note = ""
        if errors and not state["demo"]:
            try:
                weak = self.llm.weak(state["original_text"], errors)
            except UserError:
                note = "Дополнительный разбор временно недоступен. Показаны ошибки и эталонные ответы теста."
        topic_scores = defaultdict(list)
        for item in state["answers"]:
            topic_scores[item["topic"]].append(item["score"])
        strong = [topic for topic, scores in topic_scores.items() if min(scores) >= .8]
        result = {"score": round(sum(a["score"] for a in state["answers"]), 1), "total": len(state["quiz"]), "strong_topics": strong, "weak_topics": weak, "note": note}
        state.update(status="QUIZ_FINISHED", result=result)
        buttons = ([self.button(state, "Повторить ошибки", "retry")] if errors else []) + [self.button(state, "Новый тест", "quiz"), self.button(state, "Новый материал", "new")]
        output = f'Тест завершён. Результат: {result["score"]:g} / {result["total"]}.\n\nХорошо усвоено: ' + (", ".join(strong) or "пока нет тем без ошибок")
        for topic in weak:
            output += f'\n\nСтоит повторить: {topic["topic"]}\nОшибка: {topic["mistake"]}\nЧто повторить: {topic["fragment"]}'
        if note:
            output += "\n\n" + note
        return [feedback, message(output, "result", result, buttons)]

    def fallback_weak(self, state, errors):
        grouped = defaultdict(list)
        for error in errors:
            grouped[error["question"]["topic"]].append(error)
        weakest = sorted(grouped, key=lambda t: sum(1 - v["answer"]["score"] for v in grouped[t]), reverse=True)[:3]
        result = []
        for topic in weakest:
            error = grouped[topic][0]
            q = error["question"]
            reference = q.get("reference_answer", q.get("explanation", ""))
            result.append({"topic": topic, "mistake": f'На вопрос «{q["question"]}» ответ: {error["answer"]["answer"]}', "fragment": reference})
        return result

    def answer_token(self, identity):
        state = self.state(identity)
        return f'{state.get("quiz_id", "")}:{state["current_question"]}' if state["status"] == "QUIZ_ACTIVE" else None
