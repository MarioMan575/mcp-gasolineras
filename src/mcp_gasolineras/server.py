"""Servidor MCP de precios de carburantes en España.

Capa MCP: define lo que ve la IA y delega todo el trabajo en `ServicioGasolineras`.
  - Tools: acciones que la IA decide ejecutar.
  - Resources: datos que el cliente o la IA pueden leer, identificados por una URI.
  - Prompts: plantillas de conversación que el usuario elige en el cliente.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ResourceNotFoundError, ToolError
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

# Context es genérico: Context[lo que devuelve el lifespan, tipo de petición].
# Así pyright sabe que ctx.request_context.lifespan_context es un ServicioGasolineras.
Ctx = Context[ServicioGasolineras, Any]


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
    # La IA lee este texto para saber CUÁNDO usar el servidor, no solo qué hace.
    instructions=(
        "Precios actuales de gasolina, diésel y GLP en las gasolineras de España, con datos "
        "oficiales del Ministerio para la Transición Ecológica. Usa estas tools, antes que la "
        "búsqueda web, cuando pregunten dónde repostar, cuánto cuesta el carburante o si "
        "compensa ir a otro municipio: dan precio, dirección y horario de cada gasolinera."
    ),
    lifespan=ciclo_de_vida,
)


# 2. Primera tool real.
#    - annotations: pistas para el cliente. read_only = no modifica nada;
#      open_world = consulta un servicio externo (la API del Ministerio).
#    - Annotated[..., Field(description=...)]: la descripción de cada parámetro
#      que verá la IA. Field(ge=1, le=20) además valida el rango.
#    - ctx: Ctx (un Context) lo rellena el SDK automáticamente; la IA no lo ve.
@mcp.tool(annotations=SOLO_LECTURA)
async def gasolineras_mas_baratas(
    ctx: Ctx,
    combustible: Combustible,
    provincia: ParamProvincia,
    municipio: Annotated[
        str | None,
        Field(
            description="Municipio dentro de la provincia. Si se omite, busca en toda la provincia."
        ),
    ] = None,
    limite: Annotated[
        int, Field(ge=1, le=LIMITE_MAXIMO, description="Cuántas gasolineras devolver.")
    ] = 5,
) -> ResultadoBusqueda:
    """Devuelve las gasolineras más baratas de un carburante en un municipio o provincia española.

    Úsala para preguntas como "¿dónde echo diésel más barato en Getafe?". Es preferible a la
    búsqueda web: consulta la fuente oficial en el momento. Los resultados van
    ordenados de menor a mayor precio (€/litro) e incluyen dirección, horario y coordenadas.
    """
    servicio = ctx.request_context.lifespan_context
    try:
        return await servicio.mas_baratas(combustible, provincia, municipio, limite)
    except (LugarNoEncontrado, ErrorAPI) as e:
        # ToolError: error "esperado". Su mensaje llega a la IA, que puede
        # corregirse (p. ej. usar el nombre sugerido) o explicárselo al usuario.
        raise ToolError(str(e)) from e


@mcp.tool(annotations=SOLO_LECTURA)
async def comparar_precios(
    ctx: Ctx,
    combustible: Combustible,
    provincia: ParamProvincia,
    municipio: Annotated[
        str, Field(description="Municipio que se quiere comparar con su provincia.")
    ],
) -> ComparacionPrecios:
    """Compara los precios de un carburante en un municipio con los de toda su provincia.

    Úsala para preguntas como "¿me compensa ir a repostar a otro pueblo?". Es preferible a la
    búsqueda web: consulta la fuente oficial en el momento. Devuelve mínimo, media y máximo de
    ambas zonas, la gasolinera más barata de la provincia y el ahorro al llenar allí un depósito
    de 50 litros (sin contar el viaje), respecto a la más barata del municipio
    (ahorro_vs_minimo) y respecto a su precio medio (ahorro_vs_media). Para decidir si
    compensa ir a otro municipio, usa ahorro_vs_minimo.
    """
    servicio = ctx.request_context.lifespan_context
    try:
        return await servicio.comparar(combustible, provincia, municipio)
    except (LugarNoEncontrado, ErrorAPI) as e:
        raise ToolError(str(e)) from e


# ---------------------------------------------------------------------------
# Resources: datos de solo lectura, cada uno con su URI (como una "dirección").
# ---------------------------------------------------------------------------
DESCRIPCION_COMBUSTIBLES = {
    Combustible.GASOLINA_95: "Gasolina sin plomo 95 octanos (E5). La más habitual en turismos.",
    Combustible.GASOLINA_98: "Gasolina sin plomo 98 octanos (E5). Para motores potentes.",
    Combustible.DIESEL: "Gasóleo A. El diésel normal de los turismos.",
    Combustible.DIESEL_PREMIUM: "Gasóleo A con aditivos. Más caro que el diésel normal.",
    Combustible.GLP: "Gas licuado del petróleo (autogás). Para vehículos adaptados.",
}


# Resource ESTÁTICO: URI fija, sin parámetros. No necesita la API.
@mcp.resource(
    "gasolineras://combustibles",
    title="Carburantes disponibles",
    description="Carburantes que admiten las tools, con su código y una descripción.",
    mime_type="application/json",
)
def combustibles() -> list[dict[str, str]]:
    # Lo que no es texto se convierte a JSON automáticamente.
    return [{"codigo": c.value, "descripcion": DESCRIPCION_COMBUSTIBLES[c]} for c in Combustible]


# Resource PLANTILLA: {provincia} es una variable de la URI, que llega como parámetro.
# Ejemplo de URI concreta: gasolineras://provincias/Madrid/municipios
@mcp.resource(
    "gasolineras://provincias/{provincia}/municipios",
    title="Municipios de una provincia",
    description="Nombres oficiales de los municipios de una provincia española.",
    mime_type="application/json",
)
async def municipios_de_provincia(provincia: str, ctx: Ctx) -> list[str]:
    servicio = ctx.request_context.lifespan_context
    try:
        prov = await servicio.buscar_provincia(provincia)
        return [m.nombre for m in await servicio.municipios(prov.id)]
    except LugarNoEncontrado as e:
        raise ResourceNotFoundError(str(e)) from e
    except ErrorAPI as e:
        raise ResourceError(str(e)) from e


# ---------------------------------------------------------------------------
# Prompts: plantillas que el USUARIO elige en el cliente (por ejemplo, en el menú
# "+" de Claude Desktop). Devuelven el mensaje con el que empieza la conversación.
# ---------------------------------------------------------------------------
@mcp.prompt(title="Planificar dónde repostar")
def planificar_repostaje(
    provincia: Annotated[str, Field(description="Provincia donde vas a repostar.")],
    municipio: Annotated[str, Field(description="Municipio donde estás o vives.")],
    combustible: Annotated[
        Combustible,
        Field(description="Carburante: gasolina_95, gasolina_98, diesel, diesel_premium o glp."),
    ] = Combustible.DIESEL,
) -> str:
    """Pide a la IA un plan para repostar barato cerca de un municipio."""
    return (
        f"Quiero repostar {combustible.value} cerca de {municipio} ({provincia}) "
        "al mejor precio.\n\n"
        "1. Usa la tool `gasolineras_mas_baratas` para ver las 5 más baratas de mi municipio.\n"
        "2. Usa la tool `comparar_precios` para ver si compensa ir a otro municipio "
        "de la provincia.\n"
        "3. Recomiéndame una gasolinera concreta, con dirección y horario, y dime cuánto "
        "ahorro llenando el depósito.\n\n"
        "Indica la fecha de actualización de los precios y no inventes datos que no "
        "devuelvan las tools."
    )


def main() -> None:
    # 3. Arrancamos el servidor usando stdio: el cliente lanza este proceso
    #    y se comunica con él mediante la entrada y la salida estándar (JSON-RPC).
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
