"""Одна дополнительная попытка для сетевых ошибок. Без --execute только подсчёт."""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

from support.llm import settings
from .audit import key, validate
from .run import dataset, task


def transient(row):
    # Остальные провалы, в том числе пустой текст модели и ошибки проверки, не трогаем.
    errors = [c["error"] for t in row["turns"] for c in t["calls"] if c.get("error")]
    return bool(errors) and all(e.startswith("Нет ответа от LLM API") or
                                re.search(r"HTTP (?:408|429|5\d\d)\b", e) for e in errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Существующий каталог исходного запуска")
    parser.add_argument("--execute", action="store_true", help="Выполнить обращения к модели")
    args = parser.parse_args()
    folder = args.directory
    config = json.loads((folder/"config.json").read_text(encoding="utf-8"))
    data = [json.loads(s) for s in (folder/"traces.jsonl").read_text(encoding="utf-8").splitlines() if s.strip()]
    validate(data)
    if config["backend"] != "llm" or any(r["backend"] != "llm" for r in data):
        raise SystemExit("Повтор доступен только для журнала LLM.")
    jobs = {key(r): r for r in data if transient(r)}
    target = folder / "retry-api.jsonl"
    done = {}
    if target.exists():
        for line in target.read_text(encoding="utf-8").splitlines():
            item = json.loads(line)
            if key(item) not in jobs or key(item) in done:
                raise SystemExit("Обнаружена посторонняя или повторная запись. Проверьте retry-api.jsonl.")
            done[key(item)] = item
    todo = [k for k in jobs if k not in done]
    print(f"Прогонов с временными ошибками API — {len(jobs)}. Осталось повторить — {len(todo)}.")
    if not args.execute:
        print("Запросы к API не отправлены.")
        return
    if todo and settings()[1] != config["model"]:
        raise SystemExit("Имя модели в настройках отличается от исходного эксперимента.")
    cases = {c["id"]: c for c in dataset()}
    if todo:
        with target.open("a", encoding="utf-8") as out:
            for v, cid, repeat in todo:
                retry = task((cases[cid], v, repeat), backend="llm")
                out.write(json.dumps(retry, ensure_ascii=False) + "\n")
                out.flush()
                done[key(retry)] = retry
                print(f"{len(done)}/{len(jobs)} {v} {cid} #{repeat}", flush=True)
                if transient(retry):
                    print("Сбой повторился. Проверьте доступность API до следующего запуска.")
                    break
    print("Контрольный эксперимент. Первичные результаты и REPORT.md сохранены без изменений.")
    print("Проверено повторно", len(done), "из них успешно", sum(r["ok"] for r in done.values()))
    print("Повторные ошибки", Counter(t["status"] for r in done.values() for t in r["turns"]
                                       if t["status"] == "model_error"))


if __name__ == "__main__":
    main()
