"""MCP-сервер: тонкий адаптер над доменной логикой.

Инструменты только сериализуют готовые модели, вся работа выполняется в
модулях пакета. Сервер не знает о правилах извлечения — это позволяет
тестировать доменную логику отдельно от протокола.

Транспорт — stdio. Дескриптор stdout зарезервирован под кадры JSON-RPC,
поэтому логирование направлено в stderr, а ``print()`` в коде запрещён.
"""

from __future__ import annotations

import json
import logging
import sys
from typing import get_args

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .models import (
    MAX_INPUT_CHARS,
    PII_CATEGORIES,
    EntityCategory,
    ExtractResponse,
    RedactResult,
    RestoreResponse,
)
from .pipeline import extract_entities as _extract_entities
from .redaction import redact_text as _redact_text
from .redaction import restore_text as _restore_text
from .store import MappingStore

logging.basicConfig(
    level=logging.INFO,
    stream=sys.stderr,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("ner_mcp")

mcp = MCPServer(
    name="ner-mcp",
    version="0.1.0",
    description=(
        "Локальный сервер извлечения именованных сущностей и персональных "
        "данных из русского текста с обратимым обезличиванием"
    ),
)

#: Карты соответствий живут здесь и в ответы инструментов не попадают.
store = MappingStore()


@mcp.tool(
    description=(
        "Извлечь из русского текста именованные сущности (персоны, локации, "
        "организации) и персональные данные (телефоны, почта, паспорт, ИНН, "
        "СНИЛС, полис ОМС, банковская карта, адрес, дата рождения). "
        f"Длина текста — до {MAX_INPUT_CHARS} символов"
    )
)
def extract_entities(text: str) -> ExtractResponse:
    """Извлечь все поддерживаемые сущности с позициями в исходном тексте."""
    logger.info("extract_entities: получено %d символов", len(text))
    try:
        response = _extract_entities(text)
    except ValueError as exc:
        # Доменная ошибка предвидима (например, слишком длинный текст),
        # поэтому клиент должен получить её текст, а не общее «ошибка
        # выполнения инструмента».
        raise ToolError(str(exc)) from exc
    logger.info("extract_entities: найдено %d сущностей", response.total_found)
    return response


@mcp.tool(
    description=(
        "Заменить персональные данные (ФИО, телефон, почта, паспорт, ИНН, "
        "СНИЛС, полис ОМС, карта, адрес, дата рождения) плейсхолдерами вида "
        "NAME_1 и вернуть идентификатор карты соответствий. Организации и "
        "локации не заменяются. Карта соответствий остаётся на сервере и в "
        "ответ не входит: по ней восстанавливаются исходные значения, и "
        "передавать её языковой модели нельзя. Для обратной подстановки "
        f"используйте restore_text. Длина текста — до {MAX_INPUT_CHARS} символов"
    )
)
def redact_text(text: str) -> RedactResult:
    """Обезличить текст и вернуть идентификатор карты соответствий."""
    logger.info("redact_text: получено %d символов", len(text))
    try:
        response = _redact_text(text)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    redaction_id = store.put(response.mapping)
    logger.info(
        "redact_text: заменено %d вхождений, карта %s",
        response.total_replaced,
        redaction_id,
    )
    return RedactResult(
        redacted_text=response.redacted_text,
        redaction_id=redaction_id,
        total_replaced=response.total_replaced,
    )


@mcp.tool(
    description=(
        "Вернуть исходные значения на места плейсхолдеров по идентификатору "
        "карты, полученному от redact_text. Сообщает о плейсхолдерах, "
        "потерянных моделью, и о неизвестных маркерах, которых нет в карте"
    )
)
def restore_text(text: str, redaction_id: str) -> RestoreResponse:
    """Выполнить обратную подстановку по карте, сохранённой на сервере."""
    logger.info("restore_text: получено %d символов, карта %s", len(text), redaction_id)
    mapping = store.get(redaction_id)
    if mapping is None:
        raise ToolError(
            "Карта соответствий не найдена: идентификатор неизвестен или истёк. "
            "Карта хранится на сервере ограниченное время, обезличьте текст заново."
        )
    response = _restore_text(text, mapping)
    logger.info("restore_text: восстановлено %d вхождений", response.total_replaced)
    return response


@mcp.resource(
    "taxonomy://entities/categories",
    name="taxonomy",
    description="Список поддерживаемых категорий и признак персональных данных",
    mime_type="application/json",
)
def taxonomy_categories() -> str:
    """Вернуть таксономию категорий в формате JSON."""
    payload = {
        "categories": list(get_args(EntityCategory)),
        "pii_categories": sorted(PII_CATEGORIES),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


@mcp.prompt(
    description="Промпт для пересказа текста с предварительным обезличиванием"
)
def extract_and_summarize(source_text: str) -> str:
    """Собрать промпт: обезличить текст, пересказать, вернуть подстановку."""
    redacted = _redact_text(source_text)
    return (
        "Ниже обезличенный текст. Плейсхолдеры вида NAME_1, PHONE_1, "
        "PASSPORT_1 — это удалённые персональные данные, их не нужно "
        "восстанавливать или додумывать.\n\n"
        f"{redacted.redacted_text}\n\n"
        "Перескажи текст, сохранив смысл и структуру. Используй плейсхолдеры "
        "в ответе ровно в том виде, в котором они даны."
    )


def main() -> None:
    """Запустить сервер по транспорту stdio."""
    logger.info("Запуск ner-mcp по транспорту stdio")
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
