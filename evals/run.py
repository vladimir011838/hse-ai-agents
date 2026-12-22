"""По evals.ipynb: dataset → task → scorer → run → report, три повтора."""
import argparse
import json
import platform
import statistics
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from support import llm
from support.agent import Agent
from .check import snapshot, score

DATA = Path(__file__).with_name("cases.jsonl")
VARIANTS = ("single", "basic", "agent")


def dataset(split="all"):
    paths = {"dev": [DATA], "extra": [DATA.with_name("extra.jsonl")]}
    paths["all"] = paths["dev"] + paths["extra"]
    return [json.loads(line) for path in paths[split]
            for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def task(job, backend="local"):
    case, variant, repeat = job
    agent = Agent(backend, variant, case.get("max_steps", 6), case.get("fault"))
    approvals = iter(case.get("approval", []))
    turns = []
    try:
        before = snapshot(agent.shop.db)
        for text in case["turns"]:
            result = agent.start(text)
            if result["status"] == "pending":
                question = result["answer"]
                result = agent.confirm(result["token"], next(approvals, False))
                result["question"] = question
            turns.append(result)
        after = snapshot(agent.shop.db)
        errors = score(case, turns, before, after)
    finally:
        agent.close()
    tokens = [r["tokens"] for r in turns]
    return dict(id=case["id"], tag=case["tag"], repeat=repeat, variant=variant,
                backend=backend, ok=not errors, errors=errors,
                steps=sum(r["steps"] for r in turns),
                tokens=sum(tokens) if None not in tokens else None,
                local_words=sum(r["local_words"] for r in turns),
                seconds=sum(r["seconds"] for r in turns),
                changed=[t for t in after if after[t] != before[t]], turns=turns)


def run(cases, backend="local", variants=VARIANTS, runs=3, workers=1):
    jobs = [(case, variant, n) for case in cases for n in range(1, runs+1) for variant in variants]
    if workers == 1:
        for job in jobs:
            yield task(job, backend)
        return
    with ThreadPoolExecutor(max_workers=workers) as pool:
        yield from pool.map(lambda job: task(job, backend), jobs)


def summarize(rows):
    n = len(rows)
    ids = {r["id"] for r in rows}
    bad = {r["id"] for r in rows if not r["ok"]}
    sec = sorted(r["seconds"] for r in rows)
    tokens = [r["tokens"] for r in rows]
    return dict(ok=sum(r["ok"] for r in rows), n=n, stable=len(ids-bad), cases=len(ids),
                steps=statistics.mean(r["steps"] for r in rows),
                seconds=statistics.mean(sec), p95=sec[(95*n-1)//100],
                tokens=sum(tokens) if None not in tokens else None,
                local_words=statistics.mean(r["local_words"] for r in rows))


def report(rows, model):
    lines = ["# Измерения агента магазина", "", f"Режим `{rows[0]['backend']}`, модель `{model}`.", "",
             "| Версия | Успех | Доля | Все повторы | Шагов в среднем | Токенов LLM всего | Токенов LLM на прогон | Среднее, мс | p95, мс |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    variants = list(dict.fromkeys(r["variant"] for r in rows))
    for variant in variants:
        group = [r for r in rows if r["variant"] == variant]
        m = summarize(group)
        total = m["tokens"]
        mean = "н/д" if total is None else f"{total/len(group):.1f}"
        lines.append(f"| {variant} | {m['ok']}/{m['n']} | {m['ok']/m['n']:.1%} | {m['stable']}/{m['cases']} | "
                     f"{m['steps']:.2f} | {total if total is not None else 'н/д'} | {mean} | "
                     f"{1000*m['seconds']:.3f} | {1000*m['p95']:.3f} |")
    if rows[0]["backend"] == "local":
        lines += ["", "Средний объём текста на локальном входе в словах и числах за прогон — " +
                  ", ".join(f"{v} {summarize([r for r in rows if r['variant']==v])['local_words']:.1f}"
                            for v in variants) + ". Повторно прочитанные слова считаются снова."]
    lines += ["", "Каждый прогон начинается с исходной БД. Время включает реплики, инструменты и модель, "
              "без подготовки базы, проверяющего кода и ожидания человека. В автономном режиме LLM не вызывается. "
              "Для API расход берётся из usage.total_tokens. Пропущенные измерения обозначены «н/д».",
              "", "## Успешные прогоны по группам", "", "| Группа | " + " | ".join(variants) + " |",
              "|---|" + "---:|" * len(variants)]
    for tag in dict.fromkeys(r["tag"] for r in rows):
        cells = []
        for v in variants:
            group = [r for r in rows if r["tag"] == tag and r["variant"] == v]
            cells.append(f"{sum(r['ok'] for r in group)}/{len(group)}")
        lines.append(f"| {tag} | " + " | ".join(cells) + " |")
    lines += ["", "## Ошибки по кейсам", ""]
    for v in variants:
        failed = Counter((r["id"], ", ".join(r["errors"])) for r in rows if not r["ok"] and r["variant"] == v)
        lines.append(f"### {v}\n")
        if not failed:
            lines.append("Все проверки пройдены.")
        for (cid, reason), n in sorted(failed.items()):
            lines.append(f"- **{cid}** × {n} — {reason}")
        lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("local","llm"), default="local")
    parser.add_argument("--variant", choices=(*VARIANTS,"all"), default="all")
    parser.add_argument("--split", choices=["all", "dev", "extra"], default="all")
    parser.add_argument("--case", action="append", help="ID, можно указать несколько раз")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--publish", action="store_true",
                        help="Для полного прогона LiteLLM добавить таблицы в основной REPORT.md")
    parser.add_argument("--out", type=Path, help="Новая директория для результата")
    args = parser.parse_args()
    variants = VARIANTS if args.variant == "all" else (args.variant,)
    cases = [c for c in dataset(args.split) if not args.case or c["id"] in args.case]
    if not cases or args.runs < 1 or args.workers < 1:
        parser.error("Проверьте номер кейса, количество прогонов и потоков.")
    if args.publish and (args.backend != "llm" or args.case or args.split != "all"
                         or args.variant != "all" or args.runs != 3):
        parser.error("--publish доступен для полного сравнения LiteLLM по три повтора.")
    try:
        model = llm.settings()[1] if args.backend == "llm" else "1-NN + правила"
    except ValueError as exc:
        parser.error(str(exc))
    out = args.out or llm.ROOT / "runs" / f"{args.backend}-{datetime.now():%Y%m%d-%H%M%S-%f}"
    out.mkdir(parents=True, exist_ok=False)
    config = dict(model=model, backend=args.backend, variants=variants, runs=args.runs,
                  cases=len(cases), split=args.split, workers=args.workers, python=platform.python_version())
    (out / "config.json").write_text(json.dumps(config,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    rows = []
    started = time.perf_counter()
    with (out / "traces.jsonl").open("w", encoding="utf-8") as log:
        for row in run(cases, args.backend, variants, args.runs, args.workers):
            rows.append(row)
            log.write(json.dumps(row,ensure_ascii=False)+"\n")
            log.flush()
            if len(rows) == 1 and args.workers == 1 and any(
                    t["status"] == "model_error" for t in row["turns"]):
                raise SystemExit(f"Сбой первого запроса. Проверьте конфигурацию и {out}/traces.jsonl.")
            if len(rows) % 25 == 0:
                print(f"{len(rows)} / {len(cases)*args.runs*len(variants)}", flush=True)
    stats = report(rows, model)
    print(stats.split("## Ошибки")[0])
    (out / "REPORT.md").write_text(stats,encoding="utf-8")
    print(f"Результаты за {time.perf_counter()-started:.1f} с сохранены в {out}")
    if any(t["status"] == "model_error" for row in rows for t in row["turns"]):
        raise SystemExit("Встречались ошибки LLM API. Проверьте traces.jsonl.")
    if args.publish:
        if any(r["tokens"] is None for r in rows):
            raise SystemExit("Нет usage.total_tokens. Основной отчёт оставлен без изменений.")
        main_report = llm.ROOT / "REPORT.md"
        marker = "<!-- measured-litellm -->"
        original = main_report.read_text(encoding="utf-8").split(marker)[0].rstrip()
        section = stats.split("## Ошибки")[0].replace("# Измерения агента магазина", "## Измерения LiteLLM")
        main_report.write_text(original + "\n\n" + marker + "\n" + section, encoding="utf-8")
        print("Раздел LiteLLM в REPORT.md обновлён.")


if __name__ == "__main__":
    main()
