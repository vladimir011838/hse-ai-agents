"""Проверки учёта токенов и эталонной даты без обращения к модели."""
import unittest

from evals.audit import compact
from evals.check import score, snapshot
from evals.retry_api import transient
from evals.run import dataset
from support.store import Shop


class AuditTest(unittest.TestCase):
    def row(self, calls, tokens, status):
        failed = status == "model_error"
        return dict(variant="agent", id="Q01", repeat=1, tag="read", backend="llm",
                    ok=not failed, steps=len(calls), tokens=tokens, seconds=1, changed=[],
                    errors=[status] if failed else [],
                    turns=[dict(status=status, calls=calls, trace=[], answer="текст ответа")])

    def test_partial_usage(self):
        row = self.row([{"tokens": 37}, {"error": "Нет ответа от LLM API"}], None, "model_error")
        export = compact(row)
        self.assertEqual(export["known_tokens"], 37)
        self.assertEqual(export["measured_calls"], 1)
        self.assertEqual(export["complete_usage"], 0)
        self.assertEqual(export["failure_group"], "api")
        self.assertNotIn("текст ответа", str(export))
        self.assertTrue(transient(row))

    def test_no_call_is_different_from_no_usage(self):
        self.assertEqual(compact(self.row([], 0, "answer"))["known_tokens"], 0)
        row = self.row([{"tokens": None}], None, "answer")
        self.assertEqual(compact(row)["known_tokens"], "")
        self.assertFalse(transient(row))
        with self.assertRaises(ValueError):
            compact(self.row([{"tokens": 7}], 12, "answer"))

    def test_v04_certificate_date(self):
        shop = Shop()
        self.addCleanup(shop.close)
        case = next(c for c in dataset() if c["id"] == "V04")
        order, issued = shop.db.execute("""
            SELECT o.created_at, c.created_at FROM orders o
            JOIN certificates c ON c.order_id=o.id WHERE o.id='A-190'
        """).fetchone()
        state = snapshot(shop.db)
        turn = dict(status="answer", answer="Сертификат уже выдан " + issued,
                    trace=[dict(tool="get_order", args={"order_id": "A-190"}, result={})])
        self.assertEqual(score(case, [turn], state, state), [])
        turn["answer"] = "Сертификат уже выдан " + order
        self.assertIn("ответ без " + issued, score(case, [turn], state, state))
