import unittest
from unittest.mock import patch

from study.content import UserError
from study.gemma_quiz import distinct_options, generate_verified


class GemmaQuizTests(unittest.TestCase):
    def test_reordered_options_are_duplicates(self):
        self.assertFalse(distinct_options(
            "между летом и зимой", ["между зимой и летом", "осенью", "весной"]
        ))
        self.assertTrue(distinct_options(
            "сохраняется", ["не сохраняется", "возрастает", "уничтожается"]
        ))
        self.assertFalse(distinct_options(
            "давление становится ниже", ["уменьшается", "повышается", "остается прежним"]
        ))
        self.assertFalse(distinct_options(
            "материк нагревается быстрее воды", ["суша нагревается быстрее воды", "море", "воздух"]
        ))
        self.assertTrue(distinct_options(
            "давление становится ниже", ["повышается", "не уменьшается", "остается прежним"]
        ))
        self.assertTrue(distinct_options(
            "от моря к суше", ["от суши к морю", "вверх", "вниз"]
        ))

    def test_only_independently_confirmed_questions_are_published(self):
        words = ["север", "юг", "восток", "запад", "центр", "берег", "лес"]
        text = " ".join(f"Направление под номером {i} — {word}." for i, word in enumerate(words, 1))
        rows = [
            {"s": i, "q": f"Какое направление под номером {i}?", "a": word,
             "b": "горы", "c": "поле", "d": "город"}
            for i, word in enumerate(words, 1)
        ]
        rows[0]["b"] = "на север"

        def model_call(_http, _model, _system, data, *_args):
            if "questions" not in data:
                return {"questions": rows}
            verdicts = []
            for i, (question, word) in enumerate(zip(data["questions"], words)):
                answers = [key for key, label in question["options"].items() if label == word]
                if i == 0:
                    answers += [key for key, label in question["options"].items() if label == "на север"]
                verdicts.append({"id": i, "ok": i != 1, "answers": answers})
            return {"checks": verdicts}

        with patch("study.gemma_quiz.request_json", side_effect=model_call) as call:
            result = generate_verified("gemma4:e2b", text)
        self.assertEqual(call.call_count, 2)
        self.assertEqual([q["options"][q["correct_answer"]] for q in result], words[2:])
        self.assertTrue(all(q["source_quote"] in text for q in result))

        with patch("study.gemma_quiz.request_json", side_effect=[{"questions": rows}, {"checks": [{"id": i, "ok": False, "answers": []} for i in range(len(rows))]}]):
            with self.assertRaises(UserError):
                generate_verified("gemma4:e2b", text)
