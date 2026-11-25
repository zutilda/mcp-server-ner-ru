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
