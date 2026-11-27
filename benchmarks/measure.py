"""Замеры ресурсов сервера и накладных расходов протокола MCP.

Три числа, которые нужны для текста работы:

* **холодный старт** — от запуска процесса до готовности отвечать на запросы;
* **память** — резидентный размер процесса после инициализации моделей;
* **накладные расходы протокола** — разница между вызовом инструмента по stdio
  и прямым вызовом той же функции внутри процесса.

Методика замера накладных расходов взята из работы MCP-Diag (arXiv:2601.22633):
сравнивается один и тот же вызов по протоколу и напрямую, разница относится к
прямому вызову. Сравнивать «в лоб» нельзя: по протоколу добавляются
сериализация JSON-RPC и обмен через потоки.

Замеры делаются на этой машине, её характеристики попадают в отчёт: без них
числа не интерпретируемы.

Запуск:

    uv run python benchmarks/measure.py
"""

from __future__ import annotations

import json
import pathlib
import platform
import statistics
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
RESULTS = pathlib.Path(__file__).parent / "results"
SERVER = ROOT / ".venv" / "bin" / "ner-mcp"

#: Сколько раз повторять замер вызова: одного замера мало, разброс заметный.
RUNS = 30
#: Сколько раз мерить холодный старт и память.
START_RUNS = 3

SAMPLE = (
    "Клиент Иван Петров из Газпрома оформил заказ. Телефон +7 (999) 123-45-67, "
    "почта ivan.petrov@example.ru. Паспорт 45 06 123456 выдан отделом, "
    "адрес: г. Москва, ул. Ленина, д. 5, кв. 12. Дата рождения 12.03.1985."
)


def machine_info() -> dict[str, object]:
    """Собрать характеристики машины, чтобы числа были интерпретируемыми."""
    cpu_model = "неизвестно"
    cpuinfo = pathlib.Path("/proc/cpuinfo")
    if cpuinfo.exists():
        for line in cpuinfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break

    memory_total = 0
    meminfo = pathlib.Path("/proc/meminfo")
    if meminfo.exists():
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                memory_total = int(line.split()[1]) // 1024
                break

    return {
        "cpu": cpu_model,
        "cores": __import__("os").cpu_count(),
        "memory_mb": memory_total,
        "python": platform.python_version(),
        "kernel": platform.release(),
    }


def cold_start_import() -> float:
    """Время импорта модуля с моделями в отдельном процессе, секунды."""
    code = (
        "import time; start = time.perf_counter(); "
        "import ner_mcp.ner; print(time.perf_counter() - start)"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
        env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")},
    )
    return float(completed.stdout.strip())


def server_ready() -> tuple[float, subprocess.Popen, int]:
    """Запустить сервер и дождаться ответа на initialize.

    Возвращает время до готовности, процесс и его резидентную память в мегабайтах.
    """
    started = time.perf_counter()
    process = subprocess.Popen(
        [str(SERVER)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )
    _send(process, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "measure", "version": "1.0"},
        },
    })
    _read(process)
    ready = time.perf_counter() - started
    _send(process, {"jsonrpc": "2.0", "method": "notifications/initialized"})

    memory = 0
    status = pathlib.Path(f"/proc/{process.pid}/status")
    if status.exists():
        for line in status.read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                memory = int(line.split()[1]) // 1024
                break
    return ready, process, memory


def _send(process: subprocess.Popen, payload: dict) -> None:
    process.stdin.write(json.dumps(payload) + "\n")
    process.stdin.flush()


def _read(process: subprocess.Popen) -> dict:
    line = process.stdout.readline()
    if not line:
        raise RuntimeError("сервер закрыл stdout")
    return json.loads(line)


def protocol_call_times(process: subprocess.Popen, runs: int) -> list[float]:
    """Время одного вызова инструмента по протоколу, секунды."""
    times: list[float] = []
    for index in range(runs):
        started = time.perf_counter()
        _send(process, {
            "jsonrpc": "2.0", "id": 100 + index, "method": "tools/call",
            "params": {"name": "extract_entities", "arguments": {"text": SAMPLE}},
        })
        _read(process)
        times.append(time.perf_counter() - started)
    return times


def direct_call_times(runs: int) -> list[float]:
    """Время того же вызова напрямую, без протокола, секунды."""
    sys.path.insert(0, str(ROOT / "src"))
    from ner_mcp.pipeline import extract_entities

    extract_entities(SAMPLE)  # прогрев: первый вызов включает разбор синтаксиса
    times: list[float] = []
    for _ in range(runs):
        started = time.perf_counter()
        extract_entities(SAMPLE)
        times.append(time.perf_counter() - started)
    return times


def summarize(times: list[float]) -> dict[str, float]:
    return {
        "median_ms": statistics.median(times) * 1000,
        "min_ms": min(times) * 1000,
        "max_ms": max(times) * 1000,
    }


def main() -> None:
    machine = machine_info()

    starts = [cold_start_import() for _ in range(START_RUNS)]
    ready, process, memory = server_ready()
    try:
        protocol = protocol_call_times(process, RUNS)
    finally:
        process.stdin.close()
        process.wait(timeout=10)

    direct = direct_call_times(RUNS)

    protocol_stats = summarize(protocol)
    direct_stats = summarize(direct)
    overhead_ms = protocol_stats["median_ms"] - direct_stats["median_ms"]
    overhead_percent = overhead_ms / direct_stats["median_ms"] * 100

    results = {
        "machine": machine,
        "cold_start_import_s": {
            "median": statistics.median(starts),
            "min": min(starts),
            "max": max(starts),
        },
        "server_ready_s": ready,
        "resident_memory_mb": memory,
        "protocol_call": protocol_stats,
        "direct_call": direct_stats,
        "overhead_ms": overhead_ms,
        "overhead_percent": overhead_percent,
        "runs": RUNS,
    }

    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "measurements.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (RESULTS / "measurements.md").write_text(render(results), encoding="utf-8")
    print(render(results))


def render(results: dict[str, object]) -> str:
    machine = results["machine"]
    cold = results["cold_start_import_s"]
    protocol = results["protocol_call"]
    direct = results["direct_call"]
    lines = [
        "# Замеры ресурсов и накладных расходов",
        "",
        "## Машина",
        "",
        f"- Процессор: {machine['cpu']}, ядер: {machine['cores']}",
        f"- Память: {machine['memory_mb']} МБ",
        f"- Python {machine['python']}, ядро {machine['kernel']}",
        "",
        "## Холодный старт",
        "",
        f"- Импорт моделей в отдельном процессе: "
        f"{cold['median']:.2f} с (от {cold['min']:.2f} до {cold['max']:.2f})",
        f"- От запуска сервера до ответа на initialize: "
        f"{results['server_ready_s']:.2f} с",
        "",
        "## Память",
        "",
        f"- Резидентная память сервера после инициализации: "
        f"{results['resident_memory_mb']} МБ",
        "",
        "## Накладные расходы протокола",
        "",
        f"Вызовов на вариант: {results['runs']}.",
        "",
        "| Способ вызова | Медиана, мс | Минимум, мс | Максимум, мс |",
        "|---|---:|---:|---:|",
        f"| По протоколу MCP (stdio) | {protocol['median_ms']:.2f} | "
        f"{protocol['min_ms']:.2f} | {protocol['max_ms']:.2f} |",
        f"| Прямой вызов функции | {direct['median_ms']:.2f} | "
        f"{direct['min_ms']:.2f} | {direct['max_ms']:.2f} |",
        "",
        f"Разница: {results['overhead_ms']:.2f} мс, "
        f"то есть {results['overhead_percent']:.1f} % от прямого вызова.",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
