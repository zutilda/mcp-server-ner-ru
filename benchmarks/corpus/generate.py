"""Генератор синтетического корпуса русских персональных данных.

Корпус нужен, чтобы измерять качество извлечения и обезличивания: открытые
русскоязычные корпуса (NEREL и подобные) размечены на персоны, локации и
организации, но не содержат формализованных российских идентификаторов —
ИНН, СНИЛС, полиса ОМС, паспорта и номера карты.

Контрольные суммы считаются здесь заново по опубликованным алгоритмам, а не
подбираются под рабочий валидатор. После сборки каждое размеченное значение
сверяется с `ner_mcp.checksums`: если реализация и генератор разойдутся,
скрипт упадёт, и это будет означать ошибку в одном из двух мест.

Часть идентификаторов генерируется с намеренно испорченной контрольной
суммой. Такие номера не являются персональными данными и в разметку не
попадают: контур с проверкой сумм обязан их пропустить, а контур без
проверки — принять, и именно на этом различии строится абляция.

Запуск:

    uv run python benchmarks/corpus/generate.py
"""

from __future__ import annotations

import json
import pathlib
import random
import sys
from dataclasses import dataclass

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "src"))

from ner_mcp.checksums import valid_card, valid_inn, valid_oms, valid_snils  # noqa: E402

SEED = 20261125
TEXTS = 500
OUTPUT = pathlib.Path(__file__).with_name("benchmark.jsonl")

FIRST_NAMES = (
    "Иван", "Пётр", "Сергей", "Алексей", "Дмитрий", "Николай",
    "Мария", "Анна", "Ольга", "Екатерина", "Татьяна", "Ирина",
)
#: Латиница для почтовых адресов: в русских адресах имена транслитерируют,
#: а кириллические местные части поддерживаются далеко не всеми сервисами.
LATIN_NAMES = (
    "ivan", "petr", "sergey", "alexey", "dmitry", "nikolay",
    "maria", "anna", "olga", "ekaterina", "tatyana", "irina",
)
SURNAMES = (
    "Петров", "Сидоров", "Кузнецов", "Смирнов", "Волков", "Морозов",
    "Соколов", "Лебедев", "Новиков", "Фёдоров", "Егоров", "Павлов",
)
CITIES = ("Москва", "Казань", "Новосибирск", "Екатеринбург", "Самара", "Тверь")
STREETS = ("Ленина", "Гагарина", "Мира", "Садовая", "Пушкина", "Кирова")
ORGS = (
    "Газпром", "Аэрофлот", "Северсталь", "Ростелеком", "Сбербанк",
    "Почта России", "РЖД",
)

#: Пары форм одного лица: именительный и дательный падеж.
PERSON_CASES = (
    ("Иван Петров", "Ивану Петрову"),
    ("Мария Сидорова", "Марии Сидоровой"),
    ("Сергей Кузнецов", "Сергею Кузнецову"),
    ("Анна Смирнова", "Анне Смирновой"),
    ("Пётр Волков", "Петру Волкову"),
    ("Ольга Морозова", "Ольге Морозовой"),
)

#: Категории, у части которых контрольная сумма портится намеренно.
BROKEN_CATEGORIES = ("INN", "SNILS", "OMS", "CARD")
BROKEN_SHARE = 0.5

VALIDATORS = {
    "INN": valid_inn,
    "SNILS": valid_snils,
    "OMS": valid_oms,
    "CARD": valid_card,
}


def luhn_check_digit(payload: list[int]) -> int:
    """Подобрать последнюю цифру так, чтобы номер прошёл проверку Луна."""
    total = 0
    for index, digit in enumerate(reversed(payload)):
        position = index + 1  # позиция в полном номере, считая от правого края
        if position % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return (10 - total % 10) % 10


def make_inn(rng: random.Random) -> str:
    """Сгенерировать ИНН: 10 знаков для организации, 12 для человека."""
    if rng.random() < 0.5:
        digits = [rng.randint(0, 9) for _ in range(9)]
        weights = (2, 4, 10, 3, 5, 9, 4, 6, 8)
        check = sum(w * d for w, d in zip(weights, digits)) % 11 % 10
        return "".join(map(str, digits)) + str(check)

    digits = [rng.randint(0, 9) for _ in range(10)]
    weights_first = (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
    digits.append(sum(w * d for w, d in zip(weights_first, digits)) % 11 % 10)
    weights_second = (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
    digits.append(sum(w * d for w, d in zip(weights_second, digits)) % 11 % 10)
    return "".join(map(str, digits))


def make_snils(rng: random.Random) -> str:
    """Сгенерировать СНИЛС: девять знаков и две контрольные цифры."""
    digits = [rng.randint(1, 9)] + [rng.randint(0, 9) for _ in range(8)]
    total = sum(d * (9 - i) for i, d in enumerate(digits))
    if total < 100:
        check = total
    elif total in (100, 101):
        check = 0
    else:
        check = total % 101
        if check == 100:
            check = 0
    body = "".join(map(str, digits))
    return f"{body[:3]}-{body[3:6]}-{body[6:9]} {check:02d}"


def make_oms(rng: random.Random) -> str:
    """Сгенерировать 16-значный номер полиса ОМС с верной контрольной цифрой."""
    payload = [rng.randint(0, 9) for _ in range(15)]
    return "".join(map(str, payload)) + str(luhn_check_digit(payload))


def make_card(rng: random.Random) -> str:
    """Сгенерировать номер карты, проходящий проверку Луна."""
    payload = [rng.choice((4, 5, 6))] + [rng.randint(0, 9) for _ in range(14)]
    digits = "".join(map(str, payload)) + str(luhn_check_digit(payload))
    return f"{digits[:4]} {digits[4:8]} {digits[8:12]} {digits[12:]}"


def break_checksum(rng: random.Random, value: str) -> str:
    """Испортить контрольную цифру, сохранив форму записи и длину."""
    chars = list(value)
    positions = [index for index, char in enumerate(chars) if char.isdigit()]
    index = positions[-1] if rng.random() < 0.5 else positions[-2]
    chars[index] = str((int(chars[index]) + rng.choice((1, 2, 3))) % 10)
    return "".join(chars)


def make_plain_number(rng: random.Random, length: int, validator) -> str:
    """Случайное число нужной длины, заведомо не проходящее проверку.

    Нужно для правдоподобного шума: номер заказа не должен случайно оказаться
    корректным ИНН, иначе он справедливо попадёт в результат и будет посчитан
    как ложное срабатывание у обоих вариантов контура.
    """
    while True:
        value = "".join(str(rng.randint(0, 9)) for _ in range(length))
        if not validator(value):
            return value


def make_passport(rng: random.Random) -> str:
    return f"{rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(100000, 999999)}"


def make_phone(rng: random.Random) -> str:
    operator = rng.randint(900, 999)
    tail = f"{rng.randint(100, 999)}-{rng.randint(10, 99)}-{rng.randint(10, 99)}"
    if rng.random() < 0.5:
        return f"+7 ({operator}) {tail}"
    return f"8 {operator} {tail}"


def make_email(rng: random.Random) -> str:
    name = rng.choice(LATIN_NAMES)
    return f"{name}.{rng.randint(1, 99)}@example.ru"


def make_address(rng: random.Random) -> str:
    return (
        f"г. {rng.choice(CITIES)}, ул. {rng.choice(STREETS)}, "
        f"д. {rng.randint(1, 99)}, кв. {rng.randint(1, 200)}"
    )


def make_birthdate(rng: random.Random) -> str:
    return f"{rng.randint(1, 28):02d}.{rng.randint(1, 12):02d}.{rng.randint(1950, 2005)}"


@dataclass
class Slot:
    """Вставленное значение: идёт в текст и, если не скрыто, в разметку."""

    value: str
    category: str
    hidden: bool = False


class TextBuilder:
    """Собирает текст из литералов и значений, сохраняя точные позиции."""

    def __init__(self) -> None:
        self.parts: list[str | Slot] = []

    def add(self, literal: str) -> None:
        self.parts.append(literal)

    def add_entity(self, value: str, category: str) -> None:
        self.parts.append(Slot(value=value, category=category))

    def corrupt(self, rng: random.Random) -> None:
        """Испортить контрольную сумму у части идентификаторов.

        Испорченное значение остаётся в тексте, но уходит из разметки: оно не
        является персональными данными, и контур с проверкой сумм обязан его
        пропустить.
        """
        for part in self.parts:
            if not isinstance(part, Slot) or part.category not in BROKEN_CATEGORIES:
                continue
            if rng.random() < BROKEN_SHARE:
                part.value = break_checksum(rng, part.value)
                part.hidden = True

    def build(self) -> tuple[str, list[dict[str, object]]]:
        text = "".join(
            part if isinstance(part, str) else part.value for part in self.parts
        )

        entities: list[dict[str, object]] = []
        cursor = 0
        for part in self.parts:
            if isinstance(part, str):
                cursor += len(part)
                continue
            if not part.hidden:
                entities.append(
                    {
                        "text": part.value,
                        "category": part.category,
                        "start_char": cursor,
                        "end_char": cursor + len(part.value),
                    }
                )
            cursor += len(part.value)
        return text, entities


def genre_support(rng: random.Random) -> TextBuilder:
    """Обращение в поддержку: одно лицо упомянуто в двух падежах."""
    b = TextBuilder()
    nominative, dative = rng.choice(PERSON_CASES)
    b.add("Здравствуйте! Клиент ")
    b.add_entity(nominative, "PER")
    b.add(" оформил заказ. Позвоните ")
    b.add_entity(dative, "PER")
    b.add(" для подтверждения. Телефон ")
    b.add_entity(make_phone(rng), "PHONE")
    b.add(", почта ")
    b.add_entity(make_email(rng), "EMAIL")
    b.add(". Доставка по адресу: ")
    b.add_entity(make_address(rng), "ADDRESS")
    b.add(".")
    return b


def genre_contract(rng: random.Random) -> TextBuilder:
    b = TextBuilder()
    b.add("Договор поставки. Исполнитель — ")
    b.add_entity(rng.choice(ORGS), "ORG")
    b.add(", ИНН ")
    b.add_entity(make_inn(rng), "INN")
    b.add(". Заказчик — ")
    b.add_entity(f"{rng.choice(FIRST_NAMES)} {rng.choice(SURNAMES)}", "PER")
    b.add(", паспорт ")
    b.add_entity(make_passport(rng), "PASSPORT")
    b.add(f" выдан {make_birthdate(rng)}. Адрес заказчика: ")
    b.add_entity(make_address(rng), "ADDRESS")
    b.add(". Город подписания — ")
    b.add_entity(rng.choice(CITIES), "LOC")
    b.add(".")
    return b


def genre_medical(rng: random.Random) -> TextBuilder:
    b = TextBuilder()
    b.add("Пациент ")
    b.add_entity(f"{rng.choice(FIRST_NAMES)} {rng.choice(SURNAMES)}", "PER")
    b.add(", дата рождения ")
    b.add_entity(make_birthdate(rng), "BIRTHDATE")
    b.add(", полис ОМС ")
    b.add_entity(make_oms(rng), "OMS")
    b.add(", СНИЛС ")
    b.add_entity(make_snils(rng), "SNILS")
    b.add(". Направление выдано ")
    b.add_entity(rng.choice(ORGS), "ORG")
    b.add(" в ")
    b.add_entity(rng.choice(CITIES), "LOC")
    b.add(".")
    return b


def genre_finance(rng: random.Random) -> TextBuilder:
    b = TextBuilder()
    b.add("Прошу перевести средства. Карта получателя ")
    b.add_entity(make_card(rng), "CARD")
    b.add(", получатель ")
    b.add_entity(f"{rng.choice(FIRST_NAMES)} {rng.choice(SURNAMES)}", "PER")
    b.add(", телефон ")
    b.add_entity(make_phone(rng), "PHONE")
    b.add(". Обслуживающий банк — ")
    b.add_entity(rng.choice(ORGS), "ORG")
    b.add(". Подтверждение направлено на ")
    b.add_entity(make_email(rng), "EMAIL")
    b.add(".")
    return b


def genre_noisy(rng: random.Random) -> TextBuilder:
    """Служебная записка: рядом с данными стоят похожие, но невалидные номера."""
    b = TextBuilder()
    b.add("Служебная записка. Номер заказа ")
    b.add(make_plain_number(rng, 10, valid_inn))
    b.add(", номер счёта ")
    b.add(make_plain_number(rng, 20, lambda value: False))
    b.add(". Клиент ")
    b.add_entity(f"{rng.choice(FIRST_NAMES)} {rng.choice(SURNAMES)}", "PER")
    b.add(" просит уточнить сроки. Телефон ")
    b.add_entity(make_phone(rng), "PHONE")
    b.add(". Количество позиций ")
    b.add(str(rng.randint(1, 999)))
    b.add(", дата обращения ")
    b.add(make_birthdate(rng))
    b.add(".")
    return b


GENRES = (
    ("support", genre_support),
    ("contract", genre_contract),
    ("medical", genre_medical),
    ("finance", genre_finance),
    ("noisy", genre_noisy),
)


def verify(records: list[dict[str, object]]) -> int:
    """Проверить разметку: позиции указывают на текст, суммы валидны."""
    checked = 0
    for record in records:
        text = str(record["text"])
        for entity in record["entities"]:
            span = text[int(entity["start_char"]) : int(entity["end_char"])]
            if span != entity["text"]:
                raise SystemExit(
                    f"{record['id']}: разметка не совпала с текстом: "
                    f"{span!r} != {entity['text']!r}"
                )
            validator = VALIDATORS.get(str(entity["category"]))
            if validator is None:
                continue
            if not validator(str(entity["text"])):
                raise SystemExit(
                    f"{record['id']}: {entity['category']} {entity['text']} "
                    f"помечен как валидный, но валидатор его отклоняет"
                )
            checked += 1
    return checked


def main() -> None:
    rng = random.Random(SEED)
    records: list[dict[str, object]] = []

    for index in range(TEXTS):
        genre, factory = GENRES[index % len(GENRES)]
        builder = factory(rng)
        builder.corrupt(rng)
        text, entities = builder.build()
        records.append(
            {"id": f"t{index:04d}", "genre": genre, "text": text, "entities": entities}
        )

    checked = verify(records)
    OUTPUT.write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
        encoding="utf-8",
    )
    print(f"текстов: {len(records)}")
    print(f"размеченных сущностей: {sum(len(r['entities']) for r in records)}")
    print(f"символов: {sum(len(str(r['text'])) for r in records)}")
    print(f"сверено контрольных сумм: {checked}")
    print(f"файл: {OUTPUT}")


if __name__ == "__main__":
    main()
