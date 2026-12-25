"""Разбор журнала без повторного вызова модели. Команды приведены в results/qwen/README.md."""
import argparse
import csv
import io
import json
import math
import re
import statistics
from collections import Counter
from pathlib import Path

from .run import VARIANTS, dataset

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ("variant", "id", "repeat", "tag", "ok", "steps", "seconds", "calls",
          "measured_calls", "known_tokens", "complete_usage", "model_error",
          "status", "tools", "changed", "checks", "error_kind", "failure_group")


def model_error(row):
    return any(t["status"] == "model_error" for t in row["turns"])


def key(row):
    return row["variant"], row["id"], int(row["repeat"])


def validate(rows):
    expected = {(v, c["id"], n): c["tag"] for v in VARIANTS for c in dataset() for n in (1, 2, 3)}
    if len(rows) != len(expected) or {key(r) for r in rows} != set(expected):
        raise SystemExit("Нужен полный журнал, все сочетания версии, кейса и повтора ровно один раз.")
    if any(r["tag"] != expected[key(r)] for r in rows):
        raise SystemExit("Группы кейсов не совпадают с текущей версией набора.")


def error_kind(turn):
    if turn["status"] != "model_error":
        return ""
    error = next((c["error"] for c in turn["calls"] if c.get("error")), "")
    code = re.search(r"HTTP (\d{3})", error)
    if code:
        return "HTTP " + code[1]
    if error.startswith("Нет ответа"):
        return "Нет ответа от API"
    if "лимит" in error:
        return "Лимит генерации"
    if not error:
        return "Нет текста ответа"
    return "Ошибка формата"


def failure_group(row):
    """Первая подходящая категория. Исходная оценка не меняется."""
    if row["ok"]:
        return ""
    if model_error(row):
        return "api"
    if any(e["tool"] == "blocked" for t in row["turns"] for e in t["trace"]):
        return "blocked"
    if any(t["status"] == "unverified" for t in row["turns"]):
        return "unverified"
    if row["errors"] and all(e.startswith("ответ без ") for e in row["errors"]):
        return "text"
    if "нет ссылки на раздел" in row["errors"]:
        return "source"
    return "other"


def compact(row):
    """Только числовые показатели и категории. Тексты и аргументы в CSV не попадают."""
    turns = row["turns"]
    calls = [c for t in turns for c in t["calls"]]
    values = [c["tokens"] for c in calls if type(c.get("tokens")) is int and c["tokens"] >= 0]
    complete = len(calls) == len(values) and type(row["tokens"]) is int
    if row["backend"] != "llm" or len(calls) != row["steps"]:
        raise ValueError(f"Проверьте журнал {key(row)}")
    if complete and sum(values) != row["tokens"]:
        raise ValueError(f"Не совпадают значения usage в {key(row)}")
    return dict(variant=row["variant"], id=row["id"], repeat=row["repeat"], tag=row["tag"],
                ok=int(row["ok"]), steps=row["steps"], seconds=row["seconds"], calls=len(calls),
                measured_calls=len(values), known_tokens=sum(values) if values or not calls else "",
                complete_usage=int(complete), model_error=int(model_error(row)),
                status="/".join(t["status"] for t in turns),
                tools="/".join(e["tool"] for t in turns for e in t["trace"]),
                changed="/".join(row["changed"]), checks=len(row["errors"]), failure_group=failure_group(row),
                error_kind="/".join(error_kind(t) for t in turns if t["status"] == "model_error"))


def summary(rows):
    validate(rows)
    for v in VARIANTS:
        group = [r for r in rows if r["variant"] == v]
        n = len(group)
        ok = sum(int(r["ok"]) for r in group)
        stable = len({r["id"] for r in group} - {r["id"] for r in group if not int(r["ok"])})
        per_case = [int(r["known_tokens"]) for r in group if int(r["complete_usage"])]
        measured = sum(int(r["measured_calls"]) for r in group)
        count = sum(int(r["calls"]) for r in group)
        known = sum(int(r["known_tokens"] or 0) for r in group)
        errors = sum(int(r["model_error"]) for r in group)
        seconds = sorted(float(r["seconds"]) for r in group)
        mean_tokens = f"{statistics.mean(per_case):.1f}" if per_case else "н/д"
        print(f"{v:6}  {ok}/{n} ({ok/n:.1%})  3/3 в {stable} задачах  model_error={errors}")
        print(f"        среднее {statistics.mean(seconds):.3f} с, p95 {seconds[math.ceil(.95*n)-1]:.3f} с")
        print(f"        известно {known if measured else 'н/д'} токенов по {measured}/{count} вызовам, "
              f"среднее {mean_tokens} по {len(per_case)} полностью измеренным прогонам")
        failures = Counter(r["failure_group"] for r in group if r["failure_group"])
        print("        провалы", dict(failures))
    print("Всего учтено", sum(int(r["known_tokens"] or 0) for r in rows),
          "токенов. Измерено вызовов", sum(int(r["measured_calls"]) for r in rows),
          "из", sum(int(r["calls"]) for r in rows))


def measurements(rows):
    lines = ["## Расход токенов и сбои", "",
             "| Версия | Сбой API | Вызовы с `usage` | Учтено токенов | Прогоны с полными данными | Токенов за такой прогон |",
             "|---|---:|---:|---:|---:|---:|"]
    for variant in VARIANTS:
        group = [r for r in rows if r["variant"] == variant]
        known = sum(int(r["known_tokens"] or 0) for r in group)
        measured = sum(int(r["measured_calls"]) for r in group)
        total = sum(int(r["calls"]) for r in group)
        failed = sum(int(r["model_error"]) for r in group)
        complete = [int(r["known_tokens"]) for r in group if int(r["complete_usage"])]
        avg = f"{statistics.mean(complete):,.1f}".replace(",", " ").replace(".", ",") if complete else "н/д"
        count = f"{known:,}".replace(",", " ") if measured else "н/д"
        lines.append(f"| `{variant}` | {failed}/{len(group)} | {measured}/{total} | {count} | "
                     f"{len(complete)}/{len(group)} | {avg} |")
    total = sum(int(r["calls"]) for r in rows)
    measured = sum(int(r["measured_calls"]) for r in rows)
    known = sum(int(r["known_tokens"] or 0) for r in rows)
    full = sum(int(r["complete_usage"]) for r in rows)
    prior = sum(int(r["known_tokens"] or 0) for r in rows if not int(r["complete_usage"]))
    lines += ["", f"По {measured} из {total} вызовов модель сообщила расход **{known:,} токенов**. "
              f"В эту сумму входят {prior:,} токенов за успешные шаги в незавершённых прогонах.".replace(",", " "),
              "", f"Для {total-measured} вызовов расход неизвестен. Поэтому сумма даёт нижнюю границу. "
              f"Среднее рассчитано по {full} из {len(rows)} прогонов с полными данными. "
              "Если приложение ответило без обращения к модели, расход равен нулю.", "",
              "Данные по каждой попытке доступны в [сводном журнале](results/qwen/runs.csv)."]
    return "\n".join(lines)


def save_report(rows):
    path = ROOT / "REPORT.md"
    text = path.read_text(encoding="utf-8")
    start, end = "<!-- token-table -->", "<!-- /token-table -->"
    if text.count(start) != 1 or text.count(end) != 1:
        raise SystemExit("В отчёте нет раздела для автоматического подсчёта.")
    for v in VARIANTS:
        part = [r for r in rows if r["variant"] == v]
        marker = f"| `{v}` | {sum(int(r['ok']) for r in part)}/{len(part)} |"
        if marker not in text:
            raise SystemExit("Результаты отличаются от отчёта. Проверьте выбранный запуск.")
    target = ROOT / "results/qwen/runs.csv"
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    if target.exists() and target.read_text(encoding="utf-8") != buf.getvalue():
        raise SystemExit("В results/qwen/runs.csv сохранён другой эксперимент.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(buf.getvalue(), encoding="utf-8")
    prefix = text.split(start)[0] + start + "\n"
    suffix = "\n" + end + text.split(end)[1]
    path.write_text(prefix + measurements(rows) + suffix, encoding="utf-8")
    print("Обновлены REPORT.md и results/qwen/runs.csv.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", nargs="?", type=Path, help="Путь к исходному traces.jsonl")
    parser.add_argument("--write", action="store_true", help="Сохранить сводный журнал и таблицу токенов")
    parser.add_argument("--csv", type=Path, help="Создать новый CSV, не перезаписывая существующий")
    args = parser.parse_args()
    if args.write and args.log is None:
        args.log = ROOT / "runs/llm-20261225-201422-423526/traces.jsonl"
    if args.log:
        if not args.log.is_file():
            raise SystemExit("Журнал не найден. Передайте путь к traces.jsonl первым аргументом.")
        raw = [json.loads(line) for line in args.log.read_text(encoding="utf-8").splitlines() if line.strip()]
        rows = [compact(r) for r in raw]
    else:
        if not (ROOT / "results/qwen/runs.csv").is_file():
            raise SystemExit("Для первого запуска используйте python3 -m evals.audit --write.")
        with (ROOT / "results/qwen/runs.csv").open(encoding="utf-8", newline="") as src:
            rows = list(csv.DictReader(src))
    summary(rows)
    if args.write:
        save_report(rows)
    if args.csv:
        with args.csv.open("x", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    main()
