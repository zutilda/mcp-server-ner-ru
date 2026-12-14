"""Демонстрация обмена по протоколу MCP.

Скрипт запускает сервер отдельным процессом, отправляет ему кадры JSON-RPC и
печатает полученные ответы. Так видно, что сервер работает именно как
MCP-сервер, а не только как библиотека: снаружи это обычные кадры протокола.

Показан полный цикл: обезличивание текста, работа модели с обезличенным
текстом и обратная подстановка по идентификатору карты. Самой карты в ответах
нет — она остаётся на сервере, иначе хост передал бы её языковой модели.

Внешние зависимости не требуются, Node.js не нужен.

Запуск:

    uv run python examples/protocol_demo.py
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

for _stream in (sys.stdout, sys.stderr):
    try:
        getattr(_stream, "reconfigure")(encoding="utf-8")
    except (AttributeError, OSError):
        pass

#: Запуск сервера тем же интерпретатором, что и скрипт: пакет уже установлен.
SERVER = [sys.executable, "-c", "from ner_mcp.server import main; main()"]

SOURCE = (
    "Клиент Иван Петров, тел. +7 (999) 123-45-67, почта ivan@example.ru, "
    "договор с Газпромом."
)

#: Ответ модели: она работает с плейсхолдерами и один из них потеряла.
MODEL_REPLY = "Связаться с NAME_1 по телефону PHONE_1, письмо на EMAIL_1."


def dump(value: Any, limit: int = 700) -> str:
    text = json.dumps(value, ensure_ascii=False, indent=2)
    if len(text) > limit:
        text = text[:limit] + "\n  ... (сокращено)"
    return text


def main() -> None:
    process = subprocess.Popen(
        SERVER,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    stdin = process.stdin
    stdout = process.stdout
    if stdin is None or stdout is None:  # pragma: no cover
        raise RuntimeError("не удалось получить потоки ввода-вывода сервера")

    def exchange(request: dict[str, Any]) -> dict[str, Any]:
        print("→ отправлено:")
        print(" ", json.dumps(request, ensure_ascii=False))
        stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
        stdin.flush()
        response = json.loads(stdout.readline())
        print("← получено:")
        print(dump(response))
        print()
        return response

    def call(index: int, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        print("=" * 78)
        print(f"Вызов инструмента {name}")
        print("=" * 78)
        response = exchange(
            {
                "jsonrpc": "2.0",
                "id": index,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )
        return response["result"]["structuredContent"]

    try:
        print("=" * 78)
        print("Рукопожатие: клиент представляется и узнаёт возможности сервера")
        print("=" * 78)
        handshake = exchange(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "protocol-demo", "version": "1.0"},
                },
            }
        )
        info = handshake["result"]["serverInfo"]
        print(f"Сервер представился как {info['name']} версии {info['version']}.")
        print()

        stdin.write(
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        )
        stdin.flush()

        print("=" * 78)
        print("Вызов tools/list")
        print("=" * 78)
        listed = exchange(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
        )
        tools = listed["result"]["tools"]
        print(f"Сервер объявил инструментов: {len(tools)}")
        for tool in tools:
            print(f"  {tool['name']}: {tool.get('description', '').splitlines()[0]}")
        print()

        redacted = call(3, "redact_text", {"text": SOURCE})
        print("Обезличенный текст:")
        print(" ", redacted["redacted_text"])
        print()
        print(f"Идентификатор карты: {redacted['redaction_id']}")
        print(f"Заменено вхождений: {redacted['total_replaced']}")
        print("Карты соответствий в ответе нет — она осталась на сервере.")
        print()

        print("=" * 78)
        print("Ответ языковой модели (имитация): модель работает с плейсхолдерами")
        print("=" * 78)
        print(" ", MODEL_REPLY)
        print()

        restored = call(
            4,
            "restore_text",
            {"text": MODEL_REPLY, "redaction_id": redacted["redaction_id"]},
        )
        print("Текст после обратной подстановки:")
        print(" ", restored["restored_text"])
        print()
        print(f"Восстановлено вхождений: {restored['total_replaced']}")
        print(f"Потеряно моделью: {restored['missing'] or 'нет'}")
        print(f"Неизвестные маркеры: {restored['unknown'] or 'нет'}")
        print()
    finally:
        stdin.close()
        process.wait(timeout=15)
        print("=" * 78)
        print(f"Сервер завершён, код выхода: {process.returncode}")
        print("=" * 78)


if __name__ == "__main__":
    main()
