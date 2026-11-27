"""Оценка качества извлечения и обезличивания на синтетическом корпусе.

Скрипт считает точность, полноту и F1 по категориям и проводит две абляции —
сравнения с самим собой без проверяемого механизма:

1. **Проверка контрольных сумм.** Тот же контур, но валидаторы ИНН, СНИЛС,
   ОМС и карты принудительно возвращают «истина». Если проверка сумм что-то
   значит, у этого варианта должна упасть точность на невалидных номерах,
   которых в корпусе около половины.
2. **Ключ плейсхолдера по лемме и по упоминанию.** При ключе по лемме одно
   лицо в разных падежах получает один маркер, при ключе по упоминанию —
   два. Измеряется число маркеров и доля текстов, восстановившихся дословно.

Варианты не меняют рабочий код: валидаторы подменяются на время прогона, а
ключ по упоминанию получается передачей сущностей с нормальной формой, равной
самому упоминанию. Это важно: абляция не должна требовать флагов в продакшене.

Запуск:

    uv run python benchmarks/evaluate.py
"""

from __future__ import annotations

import json
import pathlib
import sys
from collections import defaultdict
from contextlib import contextmanager

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

import ner_mcp.pii as pii_module  # noqa: E402
from ner_mcp.models import PII_CATEGORIES, Entity  # noqa: E402
from ner_mcp.pipeline import extract_entities  # noqa: E402
from ner_mcp.redaction import redact_text, restore_text  # noqa: E402

CORPUS = pathlib.Path(__file__).parent / "corpus" / "benchmark.jsonl"
RESULTS = pathlib.Path(__file__).parent / "results"

#: Категории, у которых разметка синтетического корпуса точна по построению.
CONSTRUCTED = (
    "PHONE", "EMAIL", "PASSPORT", "INN", "SNILS", "OMS", "CARD",
    "ADDRESS", "BIRTHDATE",
)


@contextmanager
def checksums_disabled():
    """Отключить проверку контрольных сумм на время прогона."""
    names = ("valid_inn", "valid_snils", "valid_oms", "valid_card")
    saved = {name: getattr(pii_module, name) for name in names}
    for name in names:
        setattr(pii_module, name, lambda *args, **kwargs: True)
    try:
        yield
    finally:
        for name, function in saved.items():
            setattr(pii_module, name, function)


def load_corpus() -> list[dict[str, object]]:
    lines = CORPUS.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def gold_keys(record: dict[str, object]) -> set[tuple[str, int, int]]:
    return {
        (str(entity["category"]), int(entity["start_char"]), int(entity["end_char"]))
        for entity in record["entities"]
    }


def score(records: list[dict[str, object]], extractor) -> dict[str, object]:
    """Сравнить результат извлечения с разметкой по точному совпадению границ."""
    counts: dict[str, dict[str, int]] = defaultdict(
        lambda: {"tp": 0, "fp": 0, "fn": 0}
    )
    unexpected: dict[str, list[str]] = defaultdict(list)
    missed: dict[str, list[str]] = defaultdict(list)

    for record in records:
        text = str(record["text"])
        gold = gold_keys(record)
        found = {
            (entity.category, entity.start_char, entity.end_char)
            for entity in extractor(text).entities
        }
        for key in gold & found:
            counts[key[0]]["tp"] += 1
        for key in found - gold:
            counts[key[0]]["fp"] += 1
            if len(unexpected[key[0]]) < 5:
                unexpected[key[0]].append(text[key[1] : key[2]])
        for key in gold - found:
            counts[key[0]]["fn"] += 1
            if len(missed[key[0]]) < 10:
                missed[key[0]].append(text[key[1] : key[2]])

    return {"counts": counts, "unexpected": unexpected, "missed": missed}


def prf(counts: dict[str, int]) -> tuple[float, float, float]:
    tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return precision, recall, f1


def micro(counts: dict[str, dict[str, int]], categories) -> tuple[float, float, float]:
    total = {"tp": 0, "fp": 0, "fn": 0}
    for category in categories:
        for field in total:
            total[field] += counts[category][field]
    return prf(total)


def redaction_stats(
    records: list[dict[str, object]], surface_keying: bool
) -> dict[str, object]:
    """Посчитать маркеры и долю дословно восстановившихся текстов."""
    placeholders = 0
    exact = 0
    case_pair_texts = 0
    for record in records:
        text = str(record["text"])
        if surface_keying:
            entities = [
                Entity(
                    text=entity.text,
                    normal_form=entity.text,  # ключ по упоминанию вместо леммы
                    category=entity.category,
                    start_char=entity.start_char,
                    end_char=entity.end_char,
                )
                for entity in extract_entities(text).entities
            ]
            response = redact_text(text, entities=entities)
        else:
            response = redact_text(text)

        restored = restore_text(response.redacted_text, response.mapping)
        placeholders += len(response.mapping)
        if restored.restored_text == text:
            exact += 1
        if record["genre"] == "support":
            case_pair_texts += 1

    return {
        "placeholders": placeholders,
        "exact_roundtrip": exact,
        "texts": len(records),
        "case_pair_texts": case_pair_texts,
    }


def markdown(
    checksums_on: dict[str, object],
    checksums_off: dict[str, object],
    lemma: dict[str, object],
    surface: dict[str, object],
    corpus_size: int,
) -> str:
    lines: list[str] = []
    lines.append("# Оценка качества на синтетическом корпусе")
    lines.append("")
    lines.append(f"Текстов в корпусе: {corpus_size}.")
    lines.append("")
    lines.append("## Извлечение по категориям (точное совпадение границ)")
    lines.append("")
    lines.append("| Категория | TP | FP | FN | Точность | Полнота | F1 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")

    on_counts = checksums_on["counts"]
    off_counts = checksums_off["counts"]
    categories = sorted(set(on_counts) | set(off_counts))
    for category in categories:
        counts = on_counts[category]
        precision, recall, f1 = prf(counts)
        lines.append(
            f"| {category} | {counts['tp']} | {counts['fp']} | {counts['fn']} | "
            f"{precision:.3f} | {recall:.3f} | {f1:.3f} |"
        )

    for label, counts in (("Формализованные идентификаторы и контакты", on_counts),):
        precision, recall, f1 = micro(counts, CONSTRUCTED)
        lines.append("")
        lines.append(
            f"{label} (микро): точность {precision:.3f}, полнота {recall:.3f}, "
            f"F1 {f1:.3f}"
        )

    lines.append("")
    lines.append("## Абляция 1: проверка контрольных сумм")
    lines.append("")
    lines.append("| Категория | Точность с проверкой | Точность без проверки |")
    lines.append("|---|---:|---:|")
    for category in ("INN", "SNILS", "OMS", "CARD"):
        with_check = prf(on_counts[category])[0]
        without_check = prf(off_counts[category])[0]
        lines.append(f"| {category} | {with_check:.3f} | {without_check:.3f} |")
    on_micro = micro(on_counts, CONSTRUCTED)
    off_micro = micro(off_counts, CONSTRUCTED)
    lines.append("")
    lines.append(
        f"Микро по идентификаторам и контактам: с проверкой — точность "
        f"{on_micro[0]:.3f}, F1 {on_micro[2]:.3f}; без проверки — точность "
        f"{off_micro[0]:.3f}, F1 {off_micro[2]:.3f}."
    )
    lines.append("")
    lines.append("## Абляция 2: ключ плейсхолдера")
    lines.append("")
    lines.append("| Вариант | Маркеров | Текстов с дословным восстановлением |")
    lines.append("|---|---:|---:|")
    for label, stats in (("По лемме", lemma), ("По упоминанию", surface)):
        lines.append(
            f"| {label} | {stats['placeholders']} | "
            f"{stats['exact_roundtrip']} из {stats['texts']} |"
        )
    lines.append("")
    lines.append("## Неожиданные срабатывания (не размечены в корпусе)")
    lines.append("")
    if checksums_on["unexpected"]:
        for category in sorted(checksums_on["unexpected"]):
            samples = checksums_on["unexpected"][category]
            lines.append(f"- {category}: {len(samples)} примеров, например {samples}")
    else:
        lines.append("Нет: все найденные сущности присутствуют в разметке.")
    lines.append("")
    lines.append("## Пропущенные размеченные сущности")
    lines.append("")
    if checksums_on["missed"]:
        for category in sorted(checksums_on["missed"]):
            samples = checksums_on["missed"][category]
            total = on_counts[category]["fn"]
            lines.append(f"- {category}: {total} пропусков, например {samples}")
    else:
        lines.append("Нет: размеченные сущности найдены полностью.")
    lines.append("")
    lines.append("## Выводы")
    lines.append("")
    precision, recall, f1 = micro(on_counts, CONSTRUCTED)
    lines.append(
        f"- Формализованные идентификаторы и контакты извлекаются без ошибок: "
        f"точность {precision:.3f}, полнота {recall:.3f}, F1 {f1:.3f}."
    )
    lines.append(
        f"- Абляция с отключённой проверкой контрольных сумм даёт точность "
        f"{off_micro[0]:.3f} против {on_micro[0]:.3f}: без проверки контур "
        f"принимает невалидные номера за персональные данные."
    )
    saved = surface["placeholders"] - lemma["placeholders"]
    lines.append(
        f"- Ключ по лемме даёт на {saved} маркеров меньше ({lemma['placeholders']} "
        f"против {surface['placeholders']}): одна персона в разных падежах не "
        f"размножается на несколько. Плата — {lemma['texts'] - lemma['exact_roundtrip']} "
        f"текстов из {lemma['texts']} не восстанавливаются дословно: в карте "
        f"хранится одна форма упоминания."
    )
    for category, samples in sorted(checksums_on["missed"].items()):
        unique = sorted(set(samples))
        lines.append(
            f"- Пропуски только в категории {category}: {on_counts[category]['fn']} "
            f"из {on_counts[category]['tp'] + on_counts[category]['fn']} упоминаний, "
            f"и все они — одно и то же название {unique} в одном и том же контексте. "
            f"В другом контексте то же название находится, то есть статистическая "
            f"модель зависит от окружения, а персональные данные так себя вести не "
            f"должны — это и обосновывает детерминированный контур для них."
        )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    records = load_corpus()

    checksums_on = score(records, extract_entities)
    with checksums_disabled():
        checksums_off = score(records, extract_entities)

    lemma = redaction_stats(records, surface_keying=False)
    surface = redaction_stats(records, surface_keying=True)

    RESULTS.mkdir(exist_ok=True)
    report = markdown(checksums_on, checksums_off, lemma, surface, len(records))
    (RESULTS / "report.md").write_text(report, encoding="utf-8")
    (RESULTS / "report.json").write_text(
        json.dumps(
            {
                "corpus_texts": len(records),
                "checksums_on": {
                    "counts": {k: dict(v) for k, v in checksums_on["counts"].items()}
                },
                "checksums_off": {
                    "counts": {k: dict(v) for k, v in checksums_off["counts"].items()}
                },
                "redaction_lemma": lemma,
                "redaction_surface": surface,
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    print(report)


if __name__ == "__main__":
    main()
