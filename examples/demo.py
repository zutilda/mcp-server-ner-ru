"""Демонстрация работы сервера: полный цикл обезличивания и восстановления.

Скрипт не требует сети и не обращается к внешним моделям: ответ языковой
модели имитируется строкой, чтобы демонстрация была воспроизводимой на любой
машине. Все вычисления выполняет сам серверный код.

Запуск:

    uv run python examples/demo.py
"""

from __future__ import annotations

import sys
from pathlib import Path

#: В консоли Windows кириллица иначе выводится в кодировке страницы и читается
#: как мусор, поэтому потоки принудительно переводятся в UTF-8.
for _stream in (sys.stdout, sys.stderr):
    try:
        getattr(_stream, "reconfigure")(encoding="utf-8")
    except (AttributeError, OSError):
        pass

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ner_mcp.models import PII_CATEGORIES  # noqa: E402
from ner_mcp.pipeline import extract_entities  # noqa: E402
from ner_mcp.redaction import redact_text, restore_text  # noqa: E402

SOURCE = (
    "Обращение клиента. Меня зовут Иван Петров, телефон +7 (999) 123-45-67, "
    "почта ivan.petrov@example.ru. Паспорт 45 06 123456 выдан отделом УФМС, "
    "ИНН 7707083893, адрес: г. Москва, ул. Ленина, д. 5, кв. 12. "
    "Обращаюсь по вопросу договора с Газпромом."
)

#: Имитация ответа языковой модели: плейсхолдеры должны остаться на месте.
MODEL_REPLY = (
    "Клиент NAME_1 обратился по договору с Газпромом. "
    "Связаться можно по телефону PHONE_1 или по почте EMAIL_1. "
    "Документ, удостоверяющий личность, PASSPORT_1, приложен."
)

INVALID = (
    "Проверка отсечения: номер заказа 1234567890 и счёт 40817810099910004312 "
    "не являются персональными данными."
)


def line(title: str) -> None:
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


def main() -> None:
    line("Шаг 1. Исходный текст, содержащий персональные данные")
    print(SOURCE)

    line("Шаг 2. Извлечение сущностей")
    response = extract_entities(SOURCE)
    print(f"Найдено сущностей: {response.total_found}")
    print(f"{'Категория':<10} {'Упоминание':<26} {'Нормальная форма':<22} {'Позиция'}")
    for entity in response.entities:
        print(
            f"{entity.category:<10} {entity.text:<26} {entity.normal_form:<22} "
            f"{entity.start_char}:{entity.end_char}"
        )
    personal = [entity for entity in response.entities if entity.category in PII_CATEGORIES]
    print()
    print(f"Из них персональных данных: {len(personal)}")

    line("Шаг 3. Обезличивание")
    redacted = redact_text(SOURCE)
    print(redacted.redacted_text)
    print()
    print("Карта соответствий (остаётся локально, в модель не передаётся):")
    for entry in redacted.mapping:
        print(f"  {entry.placeholder:<12} {entry.category:<10} {entry.value}")

    line("Шаг 4. Ответ языковой модели (имитация)")
    print("В модель отправлен обезличенный текст. Ответ модели:")
    print()
    print(MODEL_REPLY)

    line("Шаг 5. Обратная подстановка")
    restored = restore_text(MODEL_REPLY, redacted.mapping)
    print(restored.restored_text)
    print()
    print(f"Восстановлено вхождений: {restored.total_replaced}")
    print(f"Плейсхолдеры из карты, не встретившиеся в тексте: {restored.missing}")
    print(f"Маркеры в тексте, отсутствующие в карте: {restored.unknown}")

    line("Шаг 6. Проверка контрольных сумм")
    print(INVALID)
    print()
    found = extract_entities(INVALID)
    print(f"Найдено сущностей: {found.total_found}")
    for entity in found.entities:
        print(f"  {entity.category}: {entity.text}")
    if not found.entities:
        print("  Ни одна последовательность цифр не признана персональными данными: "
              "контрольные суммы не совпали.")


if __name__ == "__main__":
    main()
