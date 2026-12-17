"""Piezas compartidas por todos los tests (pytest carga este archivo automáticamente).

Contiene una API del Ministerio FALSA: responde con datos inventados, pero con
el mismo formato que la real (claves con tildes, precios con coma, la errata
"IDPovincia"...). Así los tests no necesitan internet y siempre dan el mismo resultado.
"""

from collections.abc import AsyncIterator, Callable

import httpx
import pytest

from mcp_gasolineras.cliente_api import VARIABLE_URL, ClienteCarburantes


# ---------------------------------------------------------------------------
# Datos de ejemplo (formato idéntico al de la API real)
# ---------------------------------------------------------------------------
def gasolinera_json(
    id_: str,
    rotulo: str,
    municipio: str,
    diesel: str = "",
    gasolina_95: str = "",
) -> dict[str, str]:
    """Una gasolinera tal como la devuelve la API. Precio "" = no vende ese carburante."""
    return {
        "IDEESS": id_,
        "Rótulo": rotulo,
        "Dirección": f"CALLE FALSA, {id_}",
        "C.P.": "28000",
        "Localidad": municipio.upper(),
        "Municipio": municipio,
        "Provincia": "MADRID",
        "Horario": "L-D: 24H",
        "Latitud": "40,416775",
        "Longitud (WGS84)": "-3,703790",
        "Precio Gasoleo A": diesel,
        "Precio Gasolina 95 E5": gasolina_95,
        "Precio Hidrogeno": "",  # clave que no usamos: debe ignorarse
    }


PROVINCIAS = [
    {"IDPovincia": "28", "IDCCAA": "13", "Provincia": "MADRID", "CCAA": "Madrid"},
    {
        "IDPovincia": "46",
        "IDCCAA": "10",
        "Provincia": "VALENCIA / VALÈNCIA",
        "CCAA": "Comunidad Valenciana",
    },
]

MUNICIPIOS_MADRID = [
    {"IDMunicipio": "4354", "IDProvincia": "28", "Municipio": "Madrid", "Provincia": "MADRID"},
    {
        "IDMunicipio": "4400",
        "IDProvincia": "28",
        "Municipio": "Rozas de Madrid (Las)",
        "Provincia": "MADRID",
    },
    {
        "IDMunicipio": "4280",
        "IDProvincia": "28",
        "Municipio": "Alcalá de Henares",
        "Provincia": "MADRID",
    },
    {
        "IDMunicipio": "4500",
        "IDProvincia": "28",
        "Municipio": "San Fernando de Henares",
        "Provincia": "MADRID",
    },
    {
        "IDMunicipio": "4510",
        "IDProvincia": "28",
        "Municipio": "San Sebastián de los Reyes",
        "Provincia": "MADRID",
    },
]

GASOLINERAS_LAS_ROZAS = [
    gasolinera_json("1", "CARA", "Rozas de Madrid (Las)", diesel="1,699", gasolina_95="1,599"),
    gasolinera_json("2", "BARATA", "Rozas de Madrid (Las)", diesel="1,459"),
    gasolinera_json("3", "MEDIA", "Rozas de Madrid (Las)", diesel="1,559", gasolina_95="1,499"),
    gasolinera_json("4", "SOLO GASOLINA", "Rozas de Madrid (Las)", gasolina_95="1,399"),
]

GASOLINERAS_PROVINCIA = [
    *GASOLINERAS_LAS_ROZAS,
    gasolinera_json("5", "LA MAS BARATA", "Fuenlabrada", diesel="1,399"),
]


def respuesta_precios(gasolineras: list[dict[str, str]]) -> dict[str, object]:
    return {
        "Fecha": "07/12/2026 10:30:00",
        "ListaEESSPrecio": gasolineras,
        "Nota": "Archivo de todas las estaciones de servicio.",
        "ResultadoConsulta": "OK",
    }


# ---------------------------------------------------------------------------
# API falsa
# ---------------------------------------------------------------------------
class ApiFalsa:
    """Imita la API del Ministerio y apunta qué rutas se han pedido."""

    def __init__(self) -> None:
        self.peticiones: list[str] = []
        # True = imita la avería real de la API: responde "OK" pero sin gasolineras.
        self.sin_precios = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        ruta = request.url.path.removeprefix("/ServiciosRESTCarburantes/PreciosCarburantes")
        self.peticiones.append(ruta)
        if self.sin_precios and ruta.startswith("/EstacionesTerrestres/"):
            return httpx.Response(200, json=respuesta_precios([]))
        respuestas: dict[str, object] = {
            "/Listados/Provincias/": PROVINCIAS,
            "/Listados/MunicipiosPorProvincia/28": MUNICIPIOS_MADRID,
            "/EstacionesTerrestres/FiltroMunicipio/4400": respuesta_precios(GASOLINERAS_LAS_ROZAS),
            "/EstacionesTerrestres/FiltroMunicipio/4354": respuesta_precios([]),
            "/EstacionesTerrestres/FiltroProvincia/28": respuesta_precios(GASOLINERAS_PROVINCIA),
        }
        if ruta in respuestas:
            return httpx.Response(200, json=respuestas[ruta])
        return httpx.Response(404)


# ---------------------------------------------------------------------------
# Fixtures: objetos que pytest crea y entrega a los tests que los piden por nombre
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def sin_url_personalizada(monkeypatch: pytest.MonkeyPatch) -> None:
    """autouse: se aplica a TODOS los tests sin pedirla.

    Borra GASOLINERAS_API_URL durante cada test, para que una variable de entorno
    del ordenador no cambie el resultado de los tests.
    """
    monkeypatch.delenv(VARIABLE_URL, raising=False)


@pytest.fixture
def api_falsa() -> ApiFalsa:
    return ApiFalsa()


@pytest.fixture
def crear_cliente(api_falsa: ApiFalsa) -> Callable[[], ClienteCarburantes]:
    """Fábrica de clientes conectados a la API falsa (la usa el test del servidor)."""
    return lambda: ClienteCarburantes(transport=httpx.MockTransport(api_falsa))


@pytest.fixture
async def cliente(
    crear_cliente: Callable[[], ClienteCarburantes],
) -> AsyncIterator[ClienteCarburantes]:
    async with crear_cliente() as c:
        yield c
