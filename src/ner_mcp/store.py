"""Хранилище карт соответствий на стороне сервера.

Карта соответствий содержит исходные персональные данные, поэтому она не
возвращается клиенту: результат вызова инструмента MCP-хост передаёт
языковой модели, и карта попала бы в её контекст. Вместо карты инструмент
обезличивания отдаёт идентификатор, по которому обратная подстановка находит
карту уже внутри сервера.

Хранилище живёт в памяти процесса: после перезапуска сервера карты теряются,
и обезличивать текст нужно заново. Это осознанный размен — карта не попадает
на диск, где её можно было бы прочитать мимо сервера.
"""

from __future__ import annotations

import secrets
import time

from .models import MappingEntry

#: Сколько карт сервер держит одновременно.
DEFAULT_MAX_ENTRIES = 64

#: Сколько живёт одна карта, в секундах.
DEFAULT_TTL_SECONDS = 3600.0


class MappingStore:
    """Карты соответствий в памяти процесса сервера."""

    def __init__(
        self,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
    ) -> None:
        if max_entries < 1:
            raise ValueError("max_entries должно быть не меньше единицы")
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self._items: dict[str, tuple[float, list[MappingEntry]]] = {}

    def put(self, mapping: list[MappingEntry]) -> str:
        """Положить карту в хранилище и вернуть её идентификатор.

        Когда места не остаётся, вытесняется самая старая карта: сервер
        длительной работы не должен расти бесконечно.
        """
        self._purge()
        while len(self._items) >= self.max_entries:
            oldest = next(iter(self._items))
            del self._items[oldest]
        redaction_id = secrets.token_hex(8)
        self._items[redaction_id] = (time.monotonic(), mapping)
        return redaction_id

    def get(self, redaction_id: str) -> list[MappingEntry] | None:
        """Найти карту по идентификатору.

        Просроченная и неизвестная карта неотличимы: обе дают ``None``.
        """
        self._purge()
        item = self._items.get(redaction_id)
        return item[1] if item is not None else None

    def _purge(self) -> None:
        if self.ttl_seconds <= 0:
            return
        deadline = time.monotonic() - self.ttl_seconds
        expired = [key for key, (created, _) in self._items.items() if created < deadline]
        for key in expired:
            del self._items[key]

    def __len__(self) -> int:
        return len(self._items)
