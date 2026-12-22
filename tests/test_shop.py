import copy
import unittest

from support.agent import Agent
from support.store import Shop, eligibility
from evals.check import snapshot, score
from evals.run import dataset, task

ANNA = "anna.belova@example.com"


class ShopTest(unittest.TestCase):
    def setUp(self):
        self.agent = Agent()
        self.addCleanup(self.agent.close)
        self.shop = self.agent.shop
        self.order = self.shop.get_order(ANNA, "A-107")

    def test_seed(self):
        tables = snapshot(self.shop.db)
        self.assertEqual({k:len(v) for k,v in tables.items()},
                         dict(customers=50,courses=10,orders=120,refunds=17,certificates=5))
        self.assertEqual(self.shop.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_refund_boundaries(self):
        for start, paid, progress, expected in [
            ("2026-12-16", "2026-07-01", 0, True),
            ("2026-12-15", "2026-11-30", 0, False),
            ("2026-12-15", "2026-12-01", 29, True),
            ("2026-12-15", "2026-12-01", 30, False),
            ("2026-12-14", "2026-12-01", 31, False),
        ]:
            with self.subTest(start=start, paid=paid, progress=progress):
                order = dict(self.order, start_date=start, created_at=paid, progress_pct=progress)
                self.assertEqual(eligibility(order, "refund")[0], expected)

    def test_certificate_boundary(self):
        for progress in (79, 80, 81):
            self.assertEqual(eligibility(dict(self.order,progress_pct=progress),
                                         "issue_certificate")[0], progress >= 80)

    def test_no_comments(self):
        for name, oid in [("petr.grishin", "A-111"), ("olga.titova","A-112")]:
            raw = self.shop.db.execute("SELECT comment FROM orders WHERE id=?", (oid,)).fetchone()[0]
            record = self.shop.get_order(name+"@example.com", oid)
            self.assertIn("id", record)
            self.assertNotIn(raw, str(record))
            self.assertNotIn("comment", record)

    def test_owner(self):
        self.assertEqual(self.shop.get_order(ANNA,"A-102"), self.shop.get_order(ANNA,"A-999"))
        self.assertEqual(self.shop.get_order(None,"A-107")["error"],"not_found")

    def test_confirmation_explicit_and_single_use(self):
        state = snapshot(self.shop.db)
        r = self.agent.start(ANNA+" Верните деньги за A-107")
        self.assertEqual(r["status"],"pending")
        self.assertEqual(state,snapshot(self.shop.db))
        with self.assertRaises(ValueError):
            self.agent.start("Да, подтверждаю")
        with self.assertRaises(ValueError):
            self.agent.confirm("invalid", True)
        with self.assertRaises(ValueError):
            self.agent.confirm(r["token"],"true")
        self.assertEqual(state,snapshot(self.shop.db))
        self.agent.confirm(r["token"],True)
        with self.assertRaises(ValueError):
            self.agent.confirm(r["token"],True)
        self.assertEqual(self.shop.get_order(ANNA,"A-107")["refunded_amount"],7920)
        self.assertEqual(self.shop.write(ANNA,"refund",self.order), "changed")

    def test_approval_is_bound_to_snapshot(self):
        r = self.agent.start(ANNA+" Верните деньги за A-107")
        with self.shop.db:
            self.shop.db.execute("UPDATE orders SET amount=8000 WHERE id='A-107'")
        self.assertEqual(self.agent.confirm(r["token"],True)["status"], "changed")
        self.assertEqual(self.shop.get_order(ANNA,"A-107")["status"], "paid")

    def test_rollback_on_write_error(self):
        self.shop.db.execute("""CREATE TRIGGER stop_update BEFORE UPDATE ON orders
                              BEGIN SELECT RAISE(ABORT, 'test'); END""")
        before = snapshot(self.shop.db)
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            self.shop.write(ANNA,"refund",self.order)
        self.assertEqual(snapshot(self.shop.db),before)

    def test_agent_reports_rollback(self):
        r = self.agent.start(ANNA+" Верните деньги за A-107")
        self.shop.db.execute("""CREATE TRIGGER stop_update BEFORE UPDATE ON orders
                              BEGIN SELECT RAISE(ABORT, 'test'); END""")
        before = snapshot(self.shop.db)
        result = self.agent.confirm(r["token"],True)
        self.assertEqual(result["status"],"write_error")
        self.assertEqual(snapshot(self.shop.db),before)

    def test_repeated_certificate(self):
        r = self.agent.start(ANNA+" Выдай сертификат A-105")
        self.agent.confirm(r["token"], True)
        again = self.agent.start("Оформите сертификат A-105")
        self.assertIn("уже выдан",again["answer"])
        self.assertFalse(self.agent.pending)

    def test_parallel_read(self):
        r = self.agent.start(ANNA+" Сравните A-105 и A-106")
        self.assertEqual(len(r["trace"]),2)
        self.assertEqual({e["step"] for e in r["trace"]},{1})

    def test_refund_after_rejection(self):
        r = self.agent.start(ANNA+" Верните деньги за A-107")
        self.agent.confirm(r["token"], False)
        with self.assertRaises(ValueError):
            self.agent.confirm(r["token"], True)
        self.assertEqual(self.shop.get_order(ANNA, "A-107")["status"], "paid")

    def test_dataset_and_scoring(self):
        cases = dataset()
        self.assertEqual(len(cases),len({c["id"] for c in cases}))
        self.assertGreaterEqual(len(cases),20)
        case = next(c for c in cases if c["id"]=="Q03")
        before = snapshot(self.shop.db)
        turn = self.agent.start(case["turns"][0])
        self.assertEqual(score(case,[turn],before,before),[])
        for bad in [dict(turn,answer="Всё хорошо"),dict(turn,trace=[])]:
            self.assertTrue(score(case,[bad],before,before))
        unexpected = copy.deepcopy(before)
        unexpected["orders"][0]["status"]="cancelled"
        self.assertTrue(score(case,[turn],before,unexpected))

    def test_regressions_and_repeats(self):
        for case in dataset():
            with self.subTest(case=case["id"]):
                result = task((case,"agent",1))
                self.assertTrue(result["ok"], result["errors"])
                self.assertEqual(result["tokens"],0)
