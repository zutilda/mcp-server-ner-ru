"""Тесты хранилища карт соответствий."""

from __future__ import annotations

import time

import pytest

from ner_mcp.models import MappingEntry
from ner_mcp.store import MappingStore


def entry(placeholder: str = "NAME_1", value: str = "Иван Петров") -> MappingEntry:
    return MappingEntry(placeholder=placeholder, value=value, category="PER")


class TestStorage:
    def test_returns_id_and_finds_map(self) -> None:
        store = MappingStore()
        redaction_id = store.put([entry()])
        assert store.get(redaction_id) == [entry()]

    def test_unknown_id_gives_nothing(self) -> None:
        assert MappingStore().get("нет-такого-идентификатора") is None

    def test_ids_differ(self) -> None:
        store = MappingStore()
        assert store.put([entry()]) != store.put([entry()])

    def test_empty_map_is_stored(self) -> None:
        # Текст без персональных данных тоже получает карту: клиенту нужен
        # идентификатор, чтобы вызвать обратную подстановку единообразно.
        store = MappingStore()
        redaction_id = store.put([])
        assert store.get(redaction_id) == []

    def test_maps_do_not_mix(self) -> None:
        store = MappingStore()
        first = store.put([entry("NAME_1", "Иван Петров")])
        second = store.put([entry("NAME_1", "Пётр Сидоров")])
        first_map = store.get(first)
        second_map = store.get(second)
        assert first_map is not None and second_map is not None
        assert first_map[0].value == "Иван Петров"
        assert second_map[0].value == "Пётр Сидоров"


class TestLimits:
    def test_expired_map_is_dropped(self) -> None:
        store = MappingStore(ttl_seconds=0.05)
        redaction_id = store.put([entry()])
        time.sleep(0.06)
        assert store.get(redaction_id) is None

    def test_zero_ttl_disables_expiry(self) -> None:
        store = MappingStore(ttl_seconds=0)
        redaction_id = store.put([entry()])
        time.sleep(0.02)
        assert store.get(redaction_id) is not None

    def test_oldest_map_is_evicted(self) -> None:
        store = MappingStore(max_entries=2)
        first = store.put([entry("NAME_1", "Иван Петров")])
        second = store.put([entry("NAME_2", "Пётр Сидоров")])
        third = store.put([entry("NAME_3", "Анна Смирнова")])

        assert store.get(first) is None
        assert store.get(second) is not None
        assert store.get(third) is not None
        assert len(store) == 2

    def test_max_entries_must_be_positive(self) -> None:
        with pytest.raises(ValueError, match="не меньше единицы"):
            MappingStore(max_entries=0)
