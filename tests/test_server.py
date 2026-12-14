"""Тесты регистрации примитивов MCP-сервера."""

from __future__ import annotations

import asyncio
import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from ner_mcp.models import MAX_INPUT_CHARS
from ner_mcp.server import mcp, taxonomy_categories


def registered_tools() -> set[str]:
    return {tool.name for tool in asyncio.run(mcp.list_tools())}


def payload(result: object) -> dict:
    """Достать структурный ответ вызова инструмента.

    ``call_tool`` типизирован как объединение с ``InputRequiredResult``,
    поэтому поле берётся через getattr: сервер запросов на ввод не задаёт.
    """
    return getattr(result, "structured_content")


class TestRegistration:
    def test_server_metadata(self) -> None:
        assert mcp.name == "ner-mcp"

    def test_tools_registered(self) -> None:
        assert registered_tools() == {"extract_entities", "redact_text", "restore_text"}

    def test_resources_registered(self) -> None:
        resources = asyncio.run(mcp.list_resources())
        uris = {str(resource.uri) for resource in resources}
        assert "taxonomy://entities/categories" in uris

    def test_prompt_registered(self) -> None:
        prompts = asyncio.run(mcp.list_prompts())
        assert "extract_and_summarize" in {prompt.name for prompt in prompts}


class TestTaxonomy:
    def test_lists_categories(self) -> None:
        payload = json.loads(taxonomy_categories())
        assert "PER" in payload["categories"]
        assert "PASSPORT" in payload["categories"]

    def test_marks_pii_categories(self) -> None:
        payload = json.loads(taxonomy_categories())
        assert "PHONE" in payload["pii_categories"]
        # ФИО — персональные данные по 152-ФЗ, поэтому входит в набор.
        assert "PER" in payload["pii_categories"]
        # Организации и локации персональными данными не являются.
        assert "ORG" not in payload["pii_categories"]
        assert "LOC" not in payload["pii_categories"]


class TestRedactionTool:
    """Обезличивание не должно отдавать карту соответствий наружу."""

    def redact(self, text: str) -> dict:
        result = asyncio.run(mcp.call_tool("redact_text", {"text": text}))
        return payload(result)

    def test_response_has_no_mapping(self) -> None:
        payload = self.redact("Клиент Иван Петров, тел. +7 (999) 123-45-67.")
        assert "mapping" not in payload
        assert payload["redaction_id"]

    def test_response_has_no_original_values(self) -> None:
        # Карта содержит исходные значения, и хост передаёт результат вызова
        # языковой модели. Поэтому в ответе инструмента не должно быть ни
        # одного исходного значения — только плейсхолдеры и идентификатор.
        payload = self.redact(
            "Клиент Иван Петров, тел. +7 (999) 123-45-67, почта ivan@example.ru."
        )
        dumped = json.dumps(payload, ensure_ascii=False)
        for value in ("Иван Петров", "123-45-67", "ivan@example.ru"):
            assert value not in dumped
        assert "NAME_1" in dumped

    def test_ids_differ_between_calls(self) -> None:
        text = "Клиент Иван Петров."
        assert self.redact(text)["redaction_id"] != self.redact(text)["redaction_id"]

    def test_tool_schema_has_only_text(self) -> None:
        tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
        assert set(tools["redact_text"].input_schema["properties"]) == {"text"}


class TestRestoreTool:
    """Обратная подстановка выполняется по идентификатору карты."""

    SOURCE = "Клиент Иван Петров, тел. +7 (999) 123-45-67."

    def redact(self, text: str = SOURCE) -> dict:
        result = asyncio.run(mcp.call_tool("redact_text", {"text": text}))
        return payload(result)

    def test_restores_by_id(self) -> None:
        redacted = self.redact()
        result = asyncio.run(
            mcp.call_tool(
                "restore_text",
                {"text": redacted["redacted_text"], "redaction_id": redacted["redaction_id"]},
            )
        )
        assert payload(result)["restored_text"] == self.SOURCE

    def test_reports_placeholders_lost_by_model(self) -> None:
        redacted = self.redact()
        result = asyncio.run(
            mcp.call_tool(
                "restore_text",
                {"text": "Клиент NAME_1.", "redaction_id": redacted["redaction_id"]},
            )
        )
        assert "PHONE_1" in payload(result)["missing"]

    def test_unknown_id_raises_tool_error(self) -> None:
        with pytest.raises(ToolError, match="не найдена"):
            asyncio.run(
                mcp.call_tool(
                    "restore_text",
                    {"text": "Клиент NAME_1.", "redaction_id": "0000000000000000"},
                )
            )

    def test_tool_schema_takes_id_not_mapping(self) -> None:
        tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
        properties = tools["restore_text"].input_schema["properties"]
        assert set(properties) == {"text", "redaction_id"}


class TestInputLimitReporting:
    def test_long_text_raises_tool_error(self) -> None:
        # ToolError — это предвиденный отказ: протокольный слой отдаёт клиенту
        # его текст в ответе с is_error. Прочие исключения превращаются в
        # общее «Error executing tool», и причина теряется.
        with pytest.raises(ToolError, match="длиннее допустимого"):
            asyncio.run(
                mcp.call_tool("extract_entities", {"text": "а" * (MAX_INPUT_CHARS + 1)})
            )

    def test_long_text_error_names_the_limit(self) -> None:
        with pytest.raises(ToolError, match=str(MAX_INPUT_CHARS)):
            asyncio.run(
                mcp.call_tool("redact_text", {"text": "а" * (MAX_INPUT_CHARS + 1)})
            )

    def test_short_text_is_not_an_error(self) -> None:
        result = asyncio.run(
            mcp.call_tool("extract_entities", {"text": "Клиент Иван Петров."})
        )
        assert result.is_error is False
