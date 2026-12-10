"""Servidor MCP de precios de carburantes en España.

Capa MCP: define lo que ve la IA (tools) y delega todo el trabajo en `ServicioGasolineras`.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from mcp_gasolineras.cliente_api import ClienteCarburantes, ErrorAPI
from mcp_gasolineras.modelos import Combustible
from mcp_gasolineras.servicio import (
    LIMITE_MAXIMO,
    ComparacionPrecios,
    LugarNoEncontrado,
    ResultadoBusqueda,
    ServicioGasolineras,
)

# Descripciones reutilizadas por varias tools.
ParamProvincia = Annotated[
    str, Field(description="Provincia española, p. ej. 'Madrid', 'Barcelona', 'A Coruña'.")
]
SOLO_LECTURA = ToolAnnotations(read_only_hint=True, open_world_hint=True)


# 1. Ciclo de vida: se ejecuta UNA vez al arrancar el servidor (antes del yield)
#    y otra al apagarlo (después del yield). Así el cliente HTTP y la caché del
#    servicio se crean una sola vez y se comparten entre todas las llamadas.
@asynccontextmanager
async def ciclo_de_vida(servidor: MCPServer) -> AsyncIterator[ServicioGasolineras]:
    async with ClienteCarburantes() as cliente:
        yield ServicioGasolineras(cliente)
    # al salir del "async with" se cierra la conexión HTTP


mcp = MCPServer(
    name="gasolineras",
    instructions=(
        "Consulta precios actualizados de carburantes en las gasolineras de España, "
        "con datos oficiales del Ministerio para la Transición Ecológica."
    ),
    lifespan=ciclo_de_vida,
)


# 2. Primera tool real.
#    - annotations: pistas para el cliente. read_only = no modifica nada;
#      open_world = consulta un servicio externo (la API del Ministerio).
#    - Annotated[..., Field(description=...)]: la descripción de cada parámetro
#      que verá la IA. Field(ge=1, le=20) además valida el rango.
#    - ctx: Context lo rellena el SDK automáticamente; la IA no lo ve.
@mcp.tool(annotations=SOLO_LECTURA)
async def gasolineras_mas_baratas(
    ctx: Context,
    combustible: Combustible,
    provincia: ParamProvincia,
    municipio: Annotated[
        str | None,
        Field(description="Municipio dentro de la provincia. Si se omite, busca en toda la provincia."),
    ] = None,
    limite: Annotated[
        int, Field(ge=1, le=LIMITE_MAXIMO, description="Cuántas gasolineras devolver.")
    ] = 5,
) -> ResultadoBusqueda:
    """Devuelve las gasolineras más baratas para un carburante en un municipio o provincia de España.

    Los resultados van ordenados de menor a mayor precio (€/litro) e incluyen
    dirección, horario y coordenadas. Usa datos oficiales actualizados varias veces al día.
    """
    servicio: ServicioGasolineras = ctx.request_context.lifespan_context
    try:
        return await servicio.mas_baratas(combustible, provincia, municipio, limite)
    except (LugarNoEncontrado, ErrorAPI) as e:
        # ToolError: error "esperado". Su mensaje llega a la IA, que puede
        # corregirse (p. ej. usar el nombre sugerido) o explicárselo al usuario.
        raise ToolError(str(e)) from e


@mcp.tool(annotations=SOLO_LECTURA)
async def comparar_precios(
    ctx: Context,
    combustible: Combustible,
    provincia: ParamProvincia,
    municipio: Annotated[str, Field(description="Municipio que se quiere comparar con su provincia.")],
) -> ComparacionPrecios:
    """Compara los precios de un carburante en un municipio con los de toda su provincia.

    Devuelve mínimo, media y máximo de ambas zonas, la gasolinera más barata de la
    provincia y cuánto se ahorraría llenando un depósito allí. Útil para responder
    "¿merece la pena ir a repostar a otro pueblo?".
    """
    servicio: ServicioGasolineras = ctx.request_context.lifespan_context
    try:
        return await servicio.comparar(combustible, provincia, municipio)
    except (LugarNoEncontrado, ErrorAPI) as e:
        raise ToolError(str(e)) from e


def main() -> None:
    # 3. Arrancamos el servidor usando stdio: el cliente lanza este proceso
    #    y se comunica con él mediante la entrada y la salida estándar (JSON-RPC).
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
