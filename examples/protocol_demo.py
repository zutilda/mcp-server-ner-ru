"""Демонстрация обмена по протоколу MCP.

Скрипт запускает сервер отдельным процессом, отправляет ему кадры JSON-RPC и
печатает полученные ответы. Так видно, что сервер работает именно как
MCP-сервер, а не только как библиотека: снаружи это обычные кадры протокола.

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

CALLS: list[tuple[str, dict[str, Any]]] = [
    (
        "tools/list",
        {},
    ),
    (
        "tools/call",
        {
            "name": "redact_text",
            "arguments": {
                "text": "Клиент Иван Петров, тел. +7 (999) 123-45-67, "
                "почта ivan@example.ru, договор с Газпромом.",
            },
        },
    ),
]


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

        for index, (method, params) in enumerate(CALLS, start=2):
            print("=" * 78)
            print(f"Вызов {method}")
            print("=" * 78)
            response = exchange(
                {"jsonrpc": "2.0", "id": index, "method": method, "params": params}
            )
            if method == "tools/list":
                tools = response["result"]["tools"]
                print(f"Сервер объявил инструментов: {len(tools)}")
                for tool in tools:
                    print(f"  {tool['name']}: {tool.get('description', '').splitlines()[0]}")
                print()
            else:
                content = response["result"]["structuredContent"]
                print("Обезличенный текст:")
                print(" ", content["redacted_text"])
                print()
    finally:
        stdin.close()
        process.wait(timeout=15)
        print("=" * 78)
        print(f"Сервер завершён, код выхода: {process.returncode}")
        print("=" * 78)


if __name__ == "__main__":
    main()
