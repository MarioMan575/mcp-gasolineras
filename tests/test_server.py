"""Tests de server.py: la tool tal como la ve un cliente MCP (en memoria, con la API falsa)."""

import json
from collections.abc import Callable

import httpx
import pytest
from conftest import ApiFalsa
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.shared.exceptions import MCPError
from mcp_types import TextContent, TextResourceContents

from mcp_gasolineras import server
from mcp_gasolineras.cliente_api import ClienteCarburantes


def texto(contenido: object) -> str:
    """Devuelve el texto de un contenido MCP (falla si es imagen, audio, etc.)."""
    assert isinstance(contenido, TextContent | TextResourceContents)
    return contenido.text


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
    assert res.structured_content["ahorro_vs_minimo"] == 3.0
    assert res.structured_content["ahorro_vs_media"] == 8.65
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
    assert "Alcalá de Henares" in texto(res.content[0])  # la sugerencia llega a la IA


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
    assert [t.uri_template for t in plantillas] == [
        "gasolineras://provincias/{provincia}/municipios"
    ]


async def test_leer_combustibles(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        res = await cliente.read_resource("gasolineras://combustibles")

    datos = json.loads(texto(res.contents[0]))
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

    municipios = json.loads(texto(res.contents[0]))
    assert "Rozas de Madrid (Las)" in municipios
    assert len(municipios) == 5


async def test_provincia_inexistente_en_resource(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        with pytest.raises(MCPError, match="MADRID"):  # el mensaje trae la sugerencia
            await cliente.read_resource("gasolineras://provincias/Madriz/municipios")


async def test_resource_con_la_api_caida(monkeypatch: pytest.MonkeyPatch) -> None:
    caida = httpx.MockTransport(lambda request: httpx.Response(503))
    monkeypatch.setattr(server, "ClienteCarburantes", lambda: ClienteCarburantes(transport=caida))
    async with Client(server.mcp) as cliente:
        with pytest.raises(MCPError):
            await cliente.read_resource("gasolineras://provincias/Madrid/municipios")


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
    assert "gasolina_95 cerca de Las Rozas (Madrid)" in texto(mensaje.content)
    assert "comparar_precios" in texto(mensaje.content)  # guía a la IA hacia nuestras tools


async def test_api_sin_precios_llega_clara_a_la_ia(
    servidor: MCPServer, api_falsa: ApiFalsa
) -> None:
    api_falsa.sin_precios = True
    async with Client(servidor) as cliente:
        res = await cliente.call_tool(
            "comparar_precios",
            {"combustible": "diesel", "provincia": "Madrid", "municipio": "Las Rozas"},
        )

    assert res.is_error
    assert "no está devolviendo precios" in texto(res.content[0])


async def test_las_descripciones_dicen_cuando_usar_las_tools(servidor: MCPServer) -> None:
    async with Client(servidor) as cliente:
        tools = (await cliente.list_tools()).tools

    assert "búsqueda web" in (servidor.instructions or "")
    for tool in tools:
        assert "Úsala para preguntas como" in (tool.description or "")
