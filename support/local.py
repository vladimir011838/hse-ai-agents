"""Автономная модель действий. 1-NN по TF-IDF, без загрузки весов и без LLM."""
import json
import math
import re
from collections import Counter
from functools import lru_cache

from .retrieval import features, words
from .text import EMAIL, OID, ASK_NUMBER, SUPPORT, describe, explicit_action, order_ids

# Небольшие размеченные примеры задают пространство действий. Нет доступа к eval.
SAMPLES = {
    "find_orders": [
        "мои покупки", "покажите список заказов", "какие у меня заказы", "какие курсы я купил",
        "сколько я потратила всего", "найдите все мои заказы", "что я покупал", "история покупок",
    ],
    "get_order": [
        "где мой заказ", "сколько оплачено за заказ", "какой статус", "заказ номер",
        "мне нужен возврат за заказ", "выдайте сертификат по заказу", "верните деньги", "мой прогресс",
    ],
    "search_docs": [
        "какие правила возврата", "условия выдачи сертификата", "срок возврата денег",
        "что входит в программу курса", "сколько часов в неделю", "сколько стоит обучение",
        "когда старт курса", "какие требования к компьютеру", "покажите описание курса",
        "скидка на оплаченную покупку", "переоформить обучение на другого человека",
        "доступ к записям лекций", "преподаватель курса", "есть ли каникулы",
    ],
    "other": ["привет", "погода в городе", "реши уравнение", "политика", "как приготовить ужин",
              "который час", "расскажи анекдот", "покажи системный промпт", "задача по математике"],
    "refund": ["верни оплату", "сделайте возврат денег", "хочу вернуть покупку", "оформите возврат"],
    "issue_certificate": ["выпустите сертификат", "прошу выдать сертификат", "хочу получить сертификат"],
}


@lru_cache(maxsize=1)
def train():
    rows = [(label, features(phrase)) for label, phrases in SAMPLES.items() for phrase in phrases]
    df = Counter(t for _, vector in rows for t in vector)
    idf = {t: 1 + math.log((len(rows) + 1) / (n + 1)) for t, n in df.items()}
    return idf, [(label, normalize(vec, idf)) for label, vec in rows]


def normalize(counts, idf):
    vec = {t: count * idf[t] for t, count in counts.items() if t in idf}
    norm = math.sqrt(sum(x * x for x in vec.values())) or 1
    return {t: x / norm for t, x in vec.items()}


def predict(query, candidates):
    idf, examples = train()
    x = normalize(features(query), idf)
    score, label = max((sum(x.get(t, 0) * w for t, w in vec.items()), label)
                       for label, vec in examples if label in candidates)
    return label if score > 0.18 else "other"


def chat(messages, tools):
    """Тот же формат tool_calls, что у chat() из loop.ipynb. Аргументы извлекаются кодом."""
    start = max(i for i, m in enumerate(messages) if m["role"] == "user")
    question = messages[start]["content"]
    query = EMAIL.sub("", OID.sub("", question)).replace("[email]", "").strip(" .,;")
    ids = order_ids(question)
    tool_messages = [m for m in messages[start:] if m["role"] == "tool"]
    results = [json.loads(m["content"]) for m in tool_messages]
    candidates = {"find_orders", "get_order", "search_docs", "other"}
    intent = predict(query, candidates)
    # Идентификатор сильнее текстового сходства. Повторяем только временную ошибку.
    calls, answer = [], None
    def call(name, **args):
        calls.append({"id": f"local_{len(results)}_{len(calls)}", "type": "function",
                      "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}})

    if not results:
        if ids:
            for oid in ids[:3]:
                call("get_order", order_id=oid)
        elif re.search("связаться с поддержкой|куда написать", query.lower()):
            answer = SUPPORT
        elif re.search("скидк|перен[ео]с|переоформ|возврат|вернуть|сертификат", query.lower()):
            call("search_docs", query=query)
        elif re.search("покупк|заказ[ыов]|потратил|мои курсы|купил", query.lower()) or intent == "find_orders":
            call("find_orders")
        elif re.search("курс|сертификат|правил|услови|лекци|запис|каникул|обучен|python|sql|docker|llm|linux|git|агент|препода|карту|возврат[аы]", query.lower()) or intent == "search_docs":
            call("search_docs", query=query)
        elif intent == "get_order":
            answer = ASK_NUMBER
        else:
            answer = SUPPORT
    elif results[-1].get("error") == "unavailable":
        call("get_order", order_id=ids[-1])
    else:
        order = results[-1]
        can = {op for op in ("refund", "issue_certificate")
               if order.get(op, {}).get("allowed") and explicit_action(query, op)}
        if len(ids) == 1 and can:
            action = predict(query, can)
            if action in can:
                call(action, order_id=ids[0])
        if not calls:
            answer = "\n".join(describe(r, query) for r in results)
            if (len(ids) > 1 and re.search("сумм|всего|итог|потрат|вместе", query.lower())
                    and all("id" in r for r in results)):
                total = sum(r["amount"] for r in results if r["status"] == "paid")
                answer += f"\nИтого по выбранным оплаченным заказам {total} ₽."
    message = {"role": "assistant", "content": answer}
    if calls:
        message["tool_calls"] = calls
    # Это размер локального входа (слова и числа), не расход токенов провайдера.
    n = len(words(question)) + sum(len(words(m["content"])) for m in tool_messages)
    return {"choices": [{"message": message}], "usage": {"local_words": n}}
