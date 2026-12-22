"""Чат с агентом в браузере или терминале."""
import argparse
import json

from support import llm
from support.agent import Agent
from support.web import serve


def console(backend, verbose):
    agent = Agent(backend)
    print("Помощник магазина. /reset — новый диалог, /exit — выход.")
    try:
        while True:
            task = input("Вы > ").strip()
            if task == "/exit":
                break
            if task == "/reset":
                agent.close()
                agent = Agent(backend)
                continue
            if not task:
                continue
            result = agent.start(task)
            if result["status"] == "pending":
                yes = input(result["answer"] + " [да/НЕТ] ").strip().lower() == "да"
                result = agent.confirm(result["token"], yes)
            print("Агент >", result["answer"])
            if verbose:
                print(json.dumps(result, indent=2, ensure_ascii=False))
    except (EOFError, KeyboardInterrupt):
        print()
    finally:
        agent.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=["local", "llm"], default="local")
    parser.add_argument("--cli", action="store_true")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    if args.backend == "llm":
        try:
            print("Режим LiteLLM ·", llm.settings()[1])
        except ValueError as error:
            parser.error(str(error))
    if args.cli:
        console(args.backend, args.trace)
    else:
        serve(args.backend, args.port)
