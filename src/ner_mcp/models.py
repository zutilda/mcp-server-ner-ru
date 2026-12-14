"""Pydantic-схемы данных сервера.

Схемы описывают публичный контракт инструментов: разметку сущностей,
результат обезличивания и результат обратной подстановки. Доменная логика
работает с этими моделями, MCP-адаптер только сериализует их.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

EntityCategory = Literal[
    "PER",
    "LOC",
    "ORG",
    "PHONE",
    "EMAIL",
    "PASSPORT",
    "INN",
    "SNILS",
    "OMS",
    "CARD",
    "ADDRESS",
    "BIRTHDATE",
]

#: Категории, которые относятся к персональным данным.
#:
#: ФИО включено намеренно: по 152-ФЗ фамилия, имя и отчество — персональные
#: данные, причём в первую очередь. Организации и локации в набор не входят:
#: сами по себе они персональными данными не являются, а для смысла текста
#: часто нужны.
PII_CATEGORIES: frozenset[str] = frozenset(
    {
        "PER",
        "PHONE",
        "EMAIL",
        "PASSPORT",
        "INN",
        "SNILS",
        "OMS",
        "CARD",
        "ADDRESS",
        "BIRTHDATE",
    }
)

#: Предельная длина входного текста в символах.
#:
#: Модель Natasha разбирает около 27 000 символов в секунду, поэтому сто
#: тысяч символов — это примерно четыре секунды работы. Всё, что длиннее,
#: отклоняется с понятной ошибкой: без ограничения мегабайтный текст
#: занимал бы десятки секунд и держал бы сервер занятым.
MAX_INPUT_CHARS = 100_000


class Entity(BaseModel):
    """Найденная сущность с позицией в исходном тексте."""

    text: str = Field(description="Исходное упоминание в тексте")
    normal_form: str = Field(description="Нормальная форма или нормализованное значение")
    category: EntityCategory = Field(description="Тип сущности")
    start_char: int = Field(ge=0, description="Индекс первого символа включительно")
    end_char: int = Field(
        ge=0,
        description="Индекс после последнего символа, как в срезах Python",
    )
    confidence: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description="Достоверность: 1.0 для проверенных регуляркой, ниже для эвристик",
    )


class ExtractResponse(BaseModel):
    """Результат извлечения сущностей."""

    total_found: int = Field(ge=0, description="Количество найденных сущностей")
    entities: list[Entity] = Field(default_factory=list)


class MappingEntry(BaseModel):
    """Соответствие плейсхолдера исходному значению."""

    placeholder: str
    value: str
    category: EntityCategory


class RedactResponse(BaseModel):
    """Результат обезличивания текста."""

    redacted_text: str = Field(description="Текст с заменой сущностей на плейсхолдеры")
    mapping: list[MappingEntry] = Field(
        default_factory=list,
        description="Карта соответствий; не должна попадать в контекст языковой модели",
    )
    total_replaced: int = Field(ge=0)


class RedactResult(BaseModel):
    """Результат обезличивания, который получает MCP-клиент.

    Карты соответствий здесь нет намеренно: карта содержит исходные значения,
    а результат вызова инструмента хост передаёт языковой модели. Клиент
    получает идентификатор и передаёт его в ``restore_text``.
    """

    redacted_text: str = Field(description="Текст с заменой сущностей на плейсхолдеры")
    redaction_id: str = Field(
        description="Идентификатор карты соответствий на сервере; передайте его в restore_text",
    )
    total_replaced: int = Field(ge=0)


class RestoreResponse(BaseModel):
    """Результат обратной подстановки плейсхолдеров."""

    restored_text: str
    total_replaced: int = Field(ge=0)
    missing: list[str] = Field(
        default_factory=list,
        description="Плейсхолдеры из карты, которых не оказалось в тексте",
    )
    unknown: list[str] = Field(
        default_factory=list,
        description="Маркеры в тексте, отсутствующие в карте",
    )
