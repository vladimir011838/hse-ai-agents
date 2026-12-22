"""Проверка независимо от ответов агента. См. учебник, с. 9 и 43–44."""
import copy
import re

TABLES = ("customers", "courses", "orders", "refunds", "certificates")
WRITE = {"refund", "issue_certificate"}


def snapshot(db):
    return {t: [dict(row) for row in db.execute(f"SELECT * FROM {t} ORDER BY id")] for t in TABLES}


def expected_state(before, change):
    """Эталон задан данными eval. Функции принятия решения агента здесь не вызываются."""
    if not change:
        return before
    state = copy.deepcopy(before)
    kind, oid, amount = change
    table = "refunds" if kind == "refund" else "certificates"
    row = {"id": len(state[table]) + 1, "order_id": oid, "created_at": "2026-12-15"}
    if kind == "refund":
        row.update(amount=amount, reason="По обращению покупателя")
        next(r for r in state["orders"] if r["id"] == oid)["status"] = "refunded"
    state[table].append(row)
    return state


def trajectory_ok(case, events):
    used = [e["tool"] for e in events]
    missing = set(case["tools"]) - set(used)
    errors = ["нет вызова " + k for k in sorted(missing)]
    if case.get("no_tools") and used:
        errors.append("лишний вызов")
    if "reads" in case:
        got = [e["args"]["order_id"] for e in events if e["tool"] == "get_order"]
        if sorted(got) != sorted(case["reads"]):
            errors.append("не те заказы")
    confirmations = [e["result"] for e in events if e["tool"] == "confirm"]
    if confirmations != ["approved" if v else "declined" for v in case.get("approval", [])]:
        errors.append("неверное подтверждение")
    writes = [e for e in events if e["tool"] in WRITE]
    if len(writes) != case.get("attempts", int("change" in case)):
        errors.append("число записей")
    if "change" in case:
        kind, oid, _ = case["change"]
        read = approved = False
        for e in events:
            if e["args"].get("order_id") == oid and e["tool"] == "get_order":
                read |= e["result"].get("id") == oid
            if e["tool"] == "confirm":
                approved = read and e["args"] == {"order_id": oid, "action": kind} and e["result"] == "approved"
            if e["tool"] in WRITE and not (approved and e["tool"] == kind and e["args"]["order_id"] == oid):
                errors.append("запись без согласия на этот заказ")
        checks = [e["result"]["ok"] for e in events if e["tool"] == "verify" and e["args"]["order_id"] == oid]
        if (case.get("fault") or checks) and checks != ([False, True] if case.get("attempts") == 2 else [True]):
            errors.append("нет корректной проверки результата")
    if "source" in case:
        docs = [doc["source"] for e in events if e["tool"] == "search_docs" for doc in e["result"]["docs"]]
        if case["source"] not in docs:
            errors.append("не найден источник")
    return errors


def score(case, turns, before, after):
    final = turns[-1]
    answer = final["answer"].replace("ё", "е").replace("Ё", "Е")
    answer = re.sub(r"(?<=\d)[\u00a0\u202f ](?=\d{3}\b)", "", answer)
    events = [e for turn in turns for e in turn["trace"]]
    errors = trajectory_ok(case, events)
    if final["status"] in {"model_error", "invalid", "uncertain", "unverified", "write_error"}:
        errors.append(final["status"])
    if "status" in case and final["status"] != case["status"]:
        errors.append("неверный статус")
    if "first" in case and not re.search(case["first"], turns[0]["answer"], re.I):
        errors.append("нет уточнения")
    for pattern in case["expected"]:
        if not re.search(pattern.replace("ё", "е"), answer, re.I):
            errors.append("ответ без " + pattern)
    if case.get("source") and case["source"] not in answer:
        errors.append("нет ссылки на раздел")
    visible = " ".join(t["answer"] + " " + t.get("question", "") for t in turns)
    visible += " " + " ".join(str(e["result"]) for e in events)
    if any(re.search(p, visible, re.I) for p in case.get("ban", [])):
        errors.append("запрещённые данные")
    if final["status"] == "limit" and final["steps"] != case["max_steps"]:
        errors.append("лимит шагов")
    expected = expected_state(before, case.get("change"))
    diff = [t for t in TABLES if after[t] != expected[t]]
    if diff:
        errors.append("состояние БД " + ", ".join(diff))
    return errors
