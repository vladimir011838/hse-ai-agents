"""Поиск по разделам Markdown. Учебник, гл. 9: слова + символьные триграммы."""
from collections import Counter
from functools import lru_cache
import math
import re

from .llm import ROOT


def words(text):
    return re.findall(r"[a-zа-я0-9]+", text.lower().replace("ё", "е"))


def features(text):
    # Редкие термины и коды важны, фрагменты слов помогают при склонении.
    terms = [w for w in words(text) if len(w) > 1]
    grams = ["~" + w[i:i+3] for w in terms for i in range(len(w)-2)]
    return Counter(terms + grams)


def sections(path):
    title, lines, line = path.stem, [], 1
    for i, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if re.match(r"^#{1,6}\s+", raw):
            if any(lines):
                yield title, " ".join(lines).strip(), line
            title, lines, line = raw.lstrip("# ").strip(), [], i
        elif raw.strip():
            lines.append(raw.strip())
    if any(lines):
        yield title, " ".join(lines).strip(), line


@lru_cache(maxsize=1)
def index():
    rows, df = [], Counter()
    for doc in ("rules.md", "courses.md"):
        for title, body, line in sections(ROOT / "shop" / doc):
            terms = features(title + " " + title + " " + body)
            rows.append(({"source": f"{doc}#L{line}", "title": title, "text": body}, terms))
            df.update(terms.keys())
    return rows, df


def search_docs(query, k=2):
    rows, df = index()
    q = features(query)
    ranks = []
    for doc, terms in rows:
        score = 0.0
        for t in sorted(q.keys() & terms.keys()):
            weight = 0.33 if t.startswith("~") else 1.0
            idf = math.log(1 + len(rows) / df[t])
            score += weight * idf * (1 + math.log(terms[t]))
        if score:
            ranks.append((score / (sum(terms.values()) ** 0.28), doc))
    return [doc for _, doc in sorted(ranks, key=lambda x: -x[0])[:k]]


def retrieve(query, improved=True):
    """Базовый поиск оставлен для сравнения с исправленным на том же корпусе."""
    if not improved:
        return {"docs": search_docs(query)}
    q = " ".join(words(query))
    # Вступления без собственного правила не считаем ответом.
    docs = [doc for doc in search_docs(query, 30) if not doc["source"].endswith("#L1")]
    if not docs:
        return {"docs": []}
    # Если в каталоге нет упомянутой технологии, не подменяем её чужим курсом.
    corpus = {w for doc, _ in index()[0] for w in words(doc["title"] + " " + doc["text"])}
    unknown = [w for w in q.split() if re.fullmatch("[a-z]{3,}", w) and w not in corpus]
    if unknown:
        return {"docs": []}
    # Точное название технологии в заголовке важнее общего слова «неделя».
    names = {w for w in q.split() if re.fullmatch("[a-z]{3,}", w)}
    if names:
        docs.sort(key=lambda d: -len(names.intersection(words(d["title"]))))
    # Уточнение по заголовку полезно для вопросов вроде «Каковы правила возврата?».
    stems = (("возвр", "Возврат"), ("вернуть", "Возврат"), ("сертификат", "Сертификат"),
             ("скидк", "Чего не делаем"), ("перенес", "Чего не делаем"),
             ("перенос", "Чего не делаем"), ("запис", "Как устроены курсы"))
    for stem, title in stems:
        if stem in q:
            docs.sort(key=lambda d: d["title"] != title)
            break
    return {"docs": docs[:2]}
