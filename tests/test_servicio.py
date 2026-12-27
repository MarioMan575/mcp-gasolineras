"""Tests de servicio.py: búsqueda por nombre, ordenación, caché y resultado final."""

import httpx
import pytest
from conftest import (
    MUNICIPIOS_MADRID,
    PROVINCIAS,
    ApiFalsa,
    gasolinera_json,
    respuesta_precios,
)

from mcp_gasolineras.cliente_api import ClienteCarburantes, ErrorAPI
from mcp_gasolineras.modelos import Combustible, Gasolinera, Municipio
from mcp_gasolineras.servicio import (
    LIMITE_MAXIMO,
    GasolineraEncontrada,
    LugarNoEncontrado,
    ServicioGasolineras,
    buscar_por_nombre,
    calcular_estadisticas,
    normalizar,
    ordenar_por_precio,
    variantes_nombre,
)

MUNICIPIOS = [Municipio.model_validate(m) for m in MUNICIPIOS_MADRID]


# --- Funciones puras ---
def test_normalizar() -> None:
    assert normalizar("  Alcalá  de HENARES ") == "alcala de henares"


def test_variantes_con_articulo_al_final() -> None:
    assert {"rozas de madrid", "las rozas de madrid"} <= variantes_nombre("Rozas de Madrid (Las)")


def test_variantes_con_apostrofo() -> None:
    assert "l'alcudia" in variantes_nombre("Alcúdia (l')")


def test_variantes_nombre_bilingue() -> None:
    variantes = variantes_nombre("VALENCIA / VALÈNCIA")
    assert "valencia" in variantes  # "valència" sin tilde también es "valencia"
    assert all("/" not in v for v in variantes)


@pytest.mark.parametrize(
    ("escrito", "oficial"),
    [
        ("Madrid", "Madrid"),
        ("alcala de henares", "Alcalá de Henares"),  # sin tilde
        ("Las Rozas de Madrid", "Rozas de Madrid (Las)"),  # artículo delante
        ("las rozas", "Rozas de Madrid (Las)"),  # nombre abreviado
    ],
)
def test_buscar_por_nombre(escrito: str, oficial: str) -> None:
    assert buscar_por_nombre(escrito, MUNICIPIOS).nombre == oficial


def test_buscar_por_nombre_sugiere_si_hay_errata() -> None:
    with pytest.raises(LugarNoEncontrado, match="Alcalá de Henares"):
        buscar_por_nombre("Alcala de Henaers", MUNICIPIOS)


def test_buscar_por_nombre_ambiguo() -> None:
    with pytest.raises(LugarNoEncontrado, match="ambiguo"):
        buscar_por_nombre("San", MUNICIPIOS)


def test_ordenar_por_precio_descarta_las_que_no_venden() -> None:
    gasolineras = [
        Gasolinera.model_validate(gasolinera_json("1", "CARA", "X", diesel="1,7")),
        Gasolinera.model_validate(gasolinera_json("2", "SIN DIESEL", "X", gasolina_95="1,3")),
        Gasolinera.model_validate(gasolinera_json("3", "BARATA", "X", diesel="1,4")),
    ]
    ordenadas = ordenar_por_precio(gasolineras, Combustible.DIESEL)
    assert [g.rotulo for g in ordenadas] == ["BARATA", "CARA"]


# --- Servicio completo (con la API falsa) ---
async def test_mas_baratas_en_municipio(cliente: ClienteCarburantes) -> None:
    servicio = ServicioGasolineras(cliente)
    r = await servicio.mas_baratas(Combustible.DIESEL, "Madrid", "Las Rozas", limite=2)

    assert r.zona == "Rozas de Madrid (Las) (MADRID)"
    assert r.total_gasolineras == 3  # "SOLO GASOLINA" no vende diésel
    assert [(g.rotulo, g.precio) for g in r.gasolineras] == [("BARATA", 1.459), ("MEDIA", 1.559)]


async def test_mas_baratas_en_toda_la_provincia(cliente: ClienteCarburantes) -> None:
    servicio = ServicioGasolineras(cliente)
    r = await servicio.mas_baratas(Combustible.DIESEL, "madrid")

    assert r.zona == "provincia de MADRID"
    assert r.gasolineras[0].rotulo == "LA MAS BARATA"


@pytest.mark.parametrize(
    ("limite", "devueltas"),
    [
        (-1, 1),  # por debajo del mínimo: se ajusta a 1
        (0, 1),
        (1, 1),
        (LIMITE_MAXIMO, LIMITE_MAXIMO),
        (LIMITE_MAXIMO + 1, LIMITE_MAXIMO),  # por encima del máximo: se recorta
    ],
)
async def test_limite_se_ajusta_al_rango_permitido(limite: int, devueltas: int) -> None:
    # Más gasolineras que el máximo: si no, el recorte no se notaría.
    total = LIMITE_MAXIMO + 5
    muchas = [gasolinera_json(str(i), f"G{i}", "Madrid", diesel="1,5") for i in range(total)]

    def responder(request: httpx.Request) -> httpx.Response:
        es_listado = "/Listados/" in request.url.path
        return httpx.Response(200, json=PROVINCIAS if es_listado else respuesta_precios(muchas))

    async with ClienteCarburantes(transport=httpx.MockTransport(responder)) as cliente:
        servicio = ServicioGasolineras(cliente)
        r = await servicio.mas_baratas(Combustible.DIESEL, "Madrid", limite=limite)

    assert len(r.gasolineras) == devueltas
    assert r.total_gasolineras == total  # el total no se recorta


async def test_limite_mayor_que_las_disponibles(cliente: ClienteCarburantes) -> None:
    servicio = ServicioGasolineras(cliente)
    r = await servicio.mas_baratas(Combustible.GASOLINA_95, "Madrid", "Las Rozas", limite=10)
    assert len(r.gasolineras) == 3  # todas las que venden gasolina 95


async def test_municipio_sin_gasolineras(cliente: ClienteCarburantes) -> None:
    servicio = ServicioGasolineras(cliente)
    r = await servicio.mas_baratas(Combustible.DIESEL, "Madrid", "Madrid")
    assert r.total_gasolineras == 0
    assert r.gasolineras == []


async def test_cache_de_listados(cliente: ClienteCarburantes, api_falsa: ApiFalsa) -> None:
    servicio = ServicioGasolineras(cliente)
    await servicio.mas_baratas(Combustible.DIESEL, "Madrid", "Las Rozas")
    await servicio.mas_baratas(Combustible.DIESEL, "Madrid", "Las Rozas")

    # Provincias y municipios se piden una sola vez; los precios, siempre.
    assert api_falsa.peticiones.count("/Listados/Provincias/") == 1
    assert api_falsa.peticiones.count("/Listados/MunicipiosPorProvincia/28") == 1
    assert api_falsa.peticiones.count("/EstacionesTerrestres/FiltroMunicipio/4400") == 2


# --- Comparación municipio / provincia ---
def test_calcular_estadisticas() -> None:
    gasolineras = [
        Gasolinera.model_validate(gasolinera_json("1", "A", "X", diesel="1,4")),
        Gasolinera.model_validate(gasolinera_json("2", "B", "X", diesel="1,6")),
        Gasolinera.model_validate(gasolinera_json("3", "SIN DIESEL", "X", gasolina_95="1,3")),
    ]
    stats = calcular_estadisticas("X", gasolineras, Combustible.DIESEL)
    assert stats is not None
    assert (stats.gasolineras, stats.minimo, stats.media, stats.maximo) == (2, 1.4, 1.5, 1.6)


def test_calcular_estadisticas_sin_datos() -> None:
    assert calcular_estadisticas("X", [], Combustible.DIESEL) is None


async def test_comparar_municipio_con_provincia(cliente: ClienteCarburantes) -> None:
    servicio = ServicioGasolineras(cliente)
    c = await servicio.comparar(Combustible.DIESEL, "Madrid", "Las Rozas")

    assert c.municipio is not None
    assert (c.municipio.minimo, c.municipio.media, c.municipio.maximo) == (1.459, 1.572, 1.699)
    assert (c.provincia.minimo, c.provincia.media) == (1.399, 1.529)
    assert c.mas_barata_provincia.rotulo == "LA MAS BARATA"
    assert c.ahorro_vs_minimo == pytest.approx(3.0)  # (1,459 - 1,399) * 50 litros
    assert c.ahorro_vs_media == pytest.approx(8.65)  # (1,572 - 1,399) * 50 litros


async def test_comparar_municipio_sin_gasolineras(cliente: ClienteCarburantes) -> None:
    servicio = ServicioGasolineras(cliente)
    c = await servicio.comparar(Combustible.DIESEL, "Madrid", "Madrid")
    assert c.municipio is None
    assert c.ahorro_vs_minimo is None
    assert c.ahorro_vs_media is None


async def test_comparar_carburante_que_nadie_vende(cliente: ClienteCarburantes) -> None:
    servicio = ServicioGasolineras(cliente)
    with pytest.raises(LugarNoEncontrado, match="glp"):
        await servicio.comparar(Combustible.GLP, "Madrid", "Las Rozas")


# --- La API responde "OK" pero sin precios (avería real de diciembre de 2026) ---
@pytest.mark.parametrize("municipio", [None, "Las Rozas"])
async def test_api_sin_precios_en_busqueda(
    cliente: ClienteCarburantes, api_falsa: ApiFalsa, municipio: str | None
) -> None:
    api_falsa.sin_precios = True
    servicio = ServicioGasolineras(cliente)
    with pytest.raises(ErrorAPI, match="no está devolviendo precios"):
        await servicio.mas_baratas(Combustible.DIESEL, "Madrid", municipio)


async def test_api_sin_precios_en_comparacion(
    cliente: ClienteCarburantes, api_falsa: ApiFalsa
) -> None:
    api_falsa.sin_precios = True
    servicio = ServicioGasolineras(cliente)
    with pytest.raises(ErrorAPI, match="no está devolviendo precios"):
        await servicio.comparar(Combustible.DIESEL, "Madrid", "Las Rozas")


def test_gasolinera_encontrada_exige_que_venda_el_carburante() -> None:
    sin_diesel = Gasolinera.model_validate(gasolinera_json("9", "X", "Madrid", gasolina_95="1,5"))
    with pytest.raises(ValueError, match="no vende diesel"):
        GasolineraEncontrada.desde(sin_diesel, Combustible.DIESEL)
