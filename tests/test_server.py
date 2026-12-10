"""Tests de server.py: la tool tal como la ve un cliente MCP (en memoria, con la API falsa)."""

from collections.abc import Callable

import json

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.shared.exceptions import MCPError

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


async def test_las_tools_estan_registradas(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        tools = {t.name: t for t in (await cliente.list_tools()).tools}

    assert set(tools) == {"gasolineras_mas_baratas", "comparar_precios"}
    assert all(t.annotations is not None and t.annotations.read_only_hint for t in tools.values())
    assert tools["gasolineras_mas_baratas"].input_schema["required"] == ["combustible", "provincia"]
    assert tools["comparar_precios"].input_schema["required"] == [
        "combustible",
        "provincia",
        "municipio",
    ]


async def test_comparar_precios(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        res = await cliente.call_tool(
            "comparar_precios",
            {"combustible": "diesel", "provincia": "Madrid", "municipio": "las rozas"},
        )

    assert not res.is_error
    assert res.structured_content is not None
    assert res.structured_content["ahorro_deposito"] == 8.65
    assert res.structured_content["mas_barata_provincia"]["rotulo"] == "LA MAS BARATA"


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


# --- Resources ---
async def test_resources_registrados(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        estaticos = (await cliente.list_resources()).resources
        plantillas = (await cliente.list_resource_templates()).resource_templates

    assert [str(r.uri) for r in estaticos] == ["gasolineras://combustibles"]
    assert [t.uri_template for t in plantillas] == ["gasolineras://provincias/{provincia}/municipios"]


async def test_leer_combustibles(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        res = await cliente.read_resource("gasolineras://combustibles")

    datos = json.loads(res.contents[0].text)
    assert [d["codigo"] for d in datos] == [
        "gasolina_95",
        "gasolina_98",
        "diesel",
        "diesel_premium",
        "glp",
    ]


async def test_leer_municipios_de_provincia(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        res = await cliente.read_resource("gasolineras://provincias/madrid/municipios")

    municipios = json.loads(res.contents[0].text)
    assert "Rozas de Madrid (Las)" in municipios
    assert len(municipios) == 5


async def test_provincia_inexistente_en_resource(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        with pytest.raises(MCPError, match="MADRID"):  # el mensaje trae la sugerencia
            await cliente.read_resource("gasolineras://provincias/Madriz/municipios")


# --- Prompts ---
async def test_prompt_registrado(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        prompts = (await cliente.list_prompts()).prompts

    assert [p.name for p in prompts] == ["planificar_repostaje"]
    argumentos = {a.name: a.required for a in prompts[0].arguments or []}
    assert argumentos == {"provincia": True, "municipio": True, "combustible": False}


async def test_prompt_genera_el_mensaje(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        res = await cliente.get_prompt(
            "planificar_repostaje",
            {"provincia": "Madrid", "municipio": "Las Rozas", "combustible": "gasolina_95"},
        )

    assert len(res.messages) == 1
    mensaje = res.messages[0]
    assert mensaje.role == "user"
    assert "gasolina_95 cerca de Las Rozas (Madrid)" in mensaje.content.text
    assert "comparar_precios" in mensaje.content.text  # guía a la IA hacia nuestras tools
