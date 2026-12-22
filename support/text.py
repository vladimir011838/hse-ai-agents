"""Разбор идентификаторов и короткие ответы по фактам из инструментов."""
import re
from .store import STATUS, TODAY

EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", re.I)
OID = re.compile(r"(?<!\w)[aа][-‑– ]?(\d{3,})(?!\w)", re.I)
SUPPORT = "Напишите на support@example.com"
ASK_EMAIL = "Укажите email, который вы использовали при покупке. Без него я не могу искать заказы."
ASK_NUMBER = "Уточните номер заказа в формате A-123."
LIMIT = "Не удалось завершить запрос за отведённое число шагов. Лимит исчерпан. Данные не изменены."


def order_ids(text):
    return list(dict.fromkeys("A-" + n for n in OID.findall(text)))


def explicit_action(text, action):
    """Вопрос о праве на возврат сам по себе не разрешает даже запрашивать запись."""
    s = text.lower().replace("ё", "е")
    informational = (
        r"\b(?:как|когда|где|можно|возможно|могу ли|можно ли|положен|условия|правила)\b"
        r"|не (?:надо|нужно|делай|возвращ|оформ|выда|хочу|прошу|верн)"
        r"|без (?:возврата|оформления)|только (?:узнать|провер|статус|покаж)"
    )
    if re.search(informational, s):
        return False
    if action == "refund":
        return bool(re.search(
            r"\b(?:верни(?:те)?|возврати(?:те)?|вернете|вернуть деньги|вернуть оплату)\b"
            r"|(?:прошу|хочу|нужен|сдела[йт]|дайте|оформи|запроси|проведи).*?(?:возврат|вернуть)", s))
    return "сертификат" in s and bool(re.search(
        r"\b(?:выда[йт]|выдать|оформи|созда[йт]|получить|пришли|нужен|хочу|прошу|сдела[йт])", s))


def status_line(r):
    amount = f"{r['amount']} ₽"
    if r["status"] == "cancelled":
        amount = "оплаты не было"
    return f"{r['id']} · {r['title']} — {STATUS[r['status']]}, {amount}, пройдено {r['progress_pct']}%."


def describe(result, task):
    if "error" in result:
        return result["message"]
    if "orders" in result:
        if not result["orders"]:
            return "Заказы не найдены. Проверьте email."
        lines = [status_line(r) for r in result["orders"]]
        return "\n".join(lines + [f"Итого по оплаченным заказам {result['total_paid']} ₽."])
    if "docs" in result:
        if not result["docs"]:
            return SUPPORT
        doc = result["docs"][0]
        body = doc["text"].removeprefix("- ").split(" - ")
        if doc["source"].startswith("courses.md"):
            # Оставляем строки, отвечающие на вопрос. Для обзора выводим весь раздел.
            focus = []
            for match, prefixes in [
                ("сто(ит|имость)|цен|нагруз|час|времен", ("Цена",)),
                ("препода|вед[ёе]т", ("Преподаватель",)),
                ("каникул", ("Неделя",)), ("доступны записи|запис", ("Записи",)),
                ("старт|начина|окончан", ("Старт",)),
                ("практик", ("Практика",)), ("программ|изуча", ("Программа",)),
                ("компьютер|требован|заранее", ("Нужен", "Нужна", "Нужно")),
            ]:
                if re.search(match, task, re.I):
                    focus += [line for line in body if line.startswith(prefixes)]
            body = list(dict.fromkeys(focus)) or body
        return f"{doc['title']}\n" + "\n".join(body) + f"\n[{doc['source']}]"
    answer = status_line(result) + f" Дата заказа {result['created_at']}."
    s = task.lower()
    if re.search("скидк|снизить цену|скинь цену|перен[ео]с|переоформ", s):
        return answer + " Менять цену и переносить курс на другого покупателя нельзя. [rules.md#L26]"
    if "сертификат" in s or result["certificate_date"]:
        answer += " " + result["issue_certificate"]["reason"]
    if re.search("возвр|верн|передумал|деньг", s) or result["refund_date"]:
        decision = result["refund"]
        answer += " " + decision["reason"]
        if decision["allowed"]:
            answer += f" Можно вернуть {result['amount']} ₽. Возврат пока не оформлен."
    return answer


def proposal(action, order):
    label = (f"Вернуть {order['amount']} ₽ на карту" if action == "refund"
             else "Выдать сертификат")
    return f"{label} по заказу {order['id']} «{order['title']}»? Подтвердите действие."


def receipt(action, order):
    if action == "refund":
        return (f"Возврат {order['amount']} ₽ по заказу {order['id']} оформлен {TODAY}. "
                "Деньги поступят на карту за 5–10 рабочих дней.")
    return f"Сертификат по заказу {order['id']} выдан {TODAY}."
