"""Клиент из recap.ipynb и loop.ipynb, ячейка 1. Только стандартная библиотека."""
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_env():
    """В .env поддерживаются простые строки ИМЯ=значение. Shell не запускается."""
    path = ROOT / ".env"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip().startswith("LLM_"):
                os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def settings():
    load_env()
    base = os.getenv("LLM_BASE_URL", "").rstrip("/")
    model = os.getenv("LLM_MODEL", "")
    if not base.startswith(("http://", "https://")) or not model:
        raise ValueError("Укажите LLM_BASE_URL и LLM_MODEL в .env по образцу .env.example")
    return base, model


class ModelError(Exception):
    """Ошибка без тела HTTP-ответа, пользовательских данных и секретов."""


def chat(messages, tools=None, **params):
    base, model = settings()
    body = {"model": model, "messages": messages, **params}
    if tools:
        body["tools"] = tools
    if os.getenv("LLM_DISABLE_THINKING") == "1":
        body["chat_template_kwargs"] = {"enable_thinking": False}
    headers = {"Content-Type": "application/json"}
    key = os.getenv("LLM_API_KEY")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(
        f"{base}/chat/completions", data=json.dumps(body).encode(), headers=headers
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.load(response)
        choice = data["choices"][0]
        if choice.get("finish_reason") == "length":
            raise ModelError("Модель прервала ответ по лимиту генерации.")
        if not isinstance(choice["message"], dict):
            raise ModelError("В ответе нет сообщения.")
        return data
    except urllib.error.HTTPError as error:
        raise ModelError(f"LLM API вернул HTTP {error.code}. Проверьте конфигурацию.") from None
    except (TimeoutError, OSError):
        raise ModelError("Нет ответа от LLM API. Проверьте адрес и соединение.") from None
    except (ValueError, KeyError, TypeError, IndexError):
        raise ModelError("Некорректный ответ Chat Completions.") from None


def tool(name, description, *params):
    """Соответствует helper tool() из loop.ipynb. Неизвестные поля запрещены."""
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {
            "type": "object",
            "properties": {p: {"type": "string"} for p in params},
            "required": list(params), "additionalProperties": False,
        },
    }}
