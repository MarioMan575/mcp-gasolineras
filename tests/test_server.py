"""Tests de server.py: la tool tal como la ve un cliente MCP (en memoria, con la API falsa)."""

from collections.abc import Callable

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer

from mcp_gasolineras import server
from mcp_gasolineras.cliente_api import ClienteCarburantes


@pytest.fixture
def servidor(
    monkeypatch: pytest.MonkeyPatch,
    crear_cliente: Callable[[], ClienteCarburantes],
) -> MCPServer:
    """El servidor MCP real, pero conectado a la API falsa.

    El servidor crea su ClienteCarburantes al arrancar: lo cambiamos por uno con la API falsa.
    Cada test abre su propia conexión con `async with Client(servidor)`: el SDK (anyio)
    exige abrirla y cerrarla en la misma tarea, así que no puede hacerse dentro de la fixture.
    """
    monkeypatch.setattr(server, "ClienteCarburantes", crear_cliente)
    return server.mcp


async def test_la_tool_esta_registrada(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        tools = (await cliente.list_tools()).tools

    assert [t.name for t in tools] == ["gasolineras_mas_baratas"]
    tool = tools[0]
    assert tool.annotations is not None and tool.annotations.read_only_hint is True
    assert tool.input_schema["required"] == ["combustible", "provincia"]


async def test_llamada_correcta(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        res = await cliente.call_tool(
            "gasolineras_mas_baratas",
            {"combustible": "diesel", "provincia": "Madrid", "municipio": "Las Rozas", "limite": 1},
        )

    assert not res.is_error
    assert res.structured_content is not None
    primera = res.structured_content["gasolineras"][0]
    assert primera["rotulo"] == "BARATA"
    assert primera["precio"] == 1.459


async def test_lugar_inexistente_devuelve_error_legible(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        res = await cliente.call_tool(
            "gasolineras_mas_baratas",
            {"combustible": "diesel", "provincia": "Madrid", "municipio": "Alcala de Henaers"},
        )

    assert res.is_error
    assert "Alcalá de Henares" in res.content[0].text  # la sugerencia llega a la IA


async def test_combustible_invalido(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        res = await cliente.call_tool(
            "gasolineras_mas_baratas", {"combustible": "gasoil", "provincia": "Madrid"}
        )

    assert res.is_error
