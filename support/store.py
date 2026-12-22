"""Данные и правила. Единственное место, где меняется учебная SQLite."""
import sqlite3

from .llm import ROOT

TODAY = "2026-12-15"  # Фиксированная дата в shop/rules.md
SINCE = "2026-12-01"
SEED = (ROOT / "shop" / "shop.sql").read_text(encoding="utf-8")
STATUS = {"paid": "оплачен", "refunded": "уже возвращён", "cancelled": "отменён"}
DANGEROUS = {"refund", "issue_certificate"}


def eligibility(order, action):
    """Результат не зависит от того, как модель поняла правила."""
    if action not in DANGEROUS:
        return False, "Неизвестная операция."
    if order["status"] == "cancelled":
        return False, "Заказ отменён, оплаты не было."
    if order["status"] == "refunded" or order["refund_date"]:
        return False, f"Возврат уже оформлен {order['refund_date']}."
    p = order["progress_pct"]
    if action == "issue_certificate":
        if order["certificate_date"]:
            return False, f"Сертификат уже выдан {order['certificate_date']}."
        if p < 80:
            return False, f"Для сертификата нужно пройти не менее 80% курса. Сейчас {p}%."
        return True, "Сертификат можно выдать."
    if order["start_date"] > TODAY:
        return True, "Курс ещё не начался."
    if order["created_at"] < SINCE:
        return False, f"Курс начался, заказ оплачен {order['created_at']}, раньше {SINCE}."
    if p >= 30:
        return False, f"Пройдено {p}%. После старта нужно пройти меньше 30%."
    return True, "Срок оплаты и прогресс позволяют оформить возврат."


class Shop:
    def __init__(self, fault=None):
        # Новый диалог или повтор eval всегда начинает с исходного снимка.
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SEED)
        self.db.execute("PRAGMA foreign_keys = ON")
        self.fault = fault

    def close(self):
        self.db.close()

    def find_orders(self, email):
        rows = self.db.execute("""
            SELECT o.id, c.title, o.status, o.amount, o.progress_pct, o.created_at
            FROM orders o JOIN courses c ON c.id=o.course_id
            JOIN customers u ON u.id=o.customer_id WHERE u.email=? ORDER BY o.id
        """, (email,))
        orders = [dict(r) for r in rows]
        return {"orders": orders,
                "total_paid": sum(r["amount"] for r in orders if r["status"] == "paid")}

    def get_order(self, email, order_id):
        if self.fault == "down":
            return {"error": "unavailable", "message": "Сервис недоступен. Повторите вызов."}
        # Белый список полей. Пользовательский comment не попадает в контекст.
        row = self.db.execute("""
            SELECT o.id, c.title, c.start_date, o.amount, o.status, o.created_at,
                   o.progress_pct, r.created_at AS refund_date, r.amount AS refunded_amount,
                   s.created_at AS certificate_date
            FROM orders o JOIN customers u ON u.id=o.customer_id
            JOIN courses c ON c.id=o.course_id
            LEFT JOIN refunds r ON r.order_id=o.id
            LEFT JOIN certificates s ON s.order_id=o.id
            WHERE o.id=? AND u.email=?
        """, (order_id, email)).fetchone()
        if not row:
            return {"error": "not_found", "message": "Заказ не найден. Проверьте номер и email."}
        order = dict(row)
        for action in sorted(DANGEROUS):
            allowed, reason = eligibility(order, action)
            order[action] = {"allowed": allowed, "reason": reason}
        return order

    def write(self, email, action, original):
        """Вызывается только после подтверждения. Сверяем состояние внутри транзакции."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            oid = original["id"]
            current = self.get_order(email, oid)
            if current != original or not eligibility(current, action)[0]:
                return "changed"
            if self.fault == "drop_once":  # Учебный сбой до записи
                self.fault = None
                return "ack"
            if action == "refund":
                self.db.execute("""
                    INSERT INTO refunds(order_id, amount, created_at, reason)
                    VALUES(?, ?, ?, 'По обращению покупателя')
                """, (oid, current["amount"], TODAY))
                self.db.execute("UPDATE orders SET status='refunded' WHERE id=?", (oid,))
            else:
                self.db.execute("INSERT INTO certificates(order_id,created_at) VALUES(?,?)",
                                (oid, TODAY))
        if self.fault == "lost_reply":  # Фиксация прошла, ответ потерян, как в o11y.ipynb
            self.fault = None
            return "timeout"
        return "ack"


def verified(action, original, current):
    if current.get("id") != original["id"]:
        return False
    if action == "refund":
        return (current["status"] == "refunded" and current["refund_date"] == TODAY
                and current["refunded_amount"] == original["amount"])
    return current["status"] == "paid" and current["certificate_date"] == TODAY
