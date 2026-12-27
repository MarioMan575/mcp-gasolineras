"""Test de extremo a extremo: arranca el servidor como un proceso real, igual que Claude Desktop.

Los demás tests usan el servidor en memoria. Este comprueba además `main()` y el transporte
stdio. No usa internet: la URL de la API apunta a un puerto local donde no escucha nadie.
"""

import sys

from mcp import Client, StdioServerParameters
from mcp_types import TextContent

from mcp_gasolineras.cliente_api import VARIABLE_URL


async def test_servidor_como_proceso_real() -> None:
    proceso = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from mcp_gasolineras import main; main()"],
        env={VARIABLE_URL: "http://127.0.0.1:9"},
    )
    async with Client(proceso) as cliente:
        tools = (await cliente.list_tools()).tools
        res = await cliente.call_tool(
            "gasolineras_mas_baratas", {"combustible": "diesel", "provincia": "Madrid"}
        )

    assert {t.name for t in tools} == {"gasolineras_mas_baratas", "comparar_precios"}
    # La API no responde: el servidor sigue vivo y lo explica en lugar de romperse.
    assert res.is_error
    assert isinstance(res.content[0], TextContent)
    assert "No se pudo consultar la API" in res.content[0].text
