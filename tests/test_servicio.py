"""Tests de servicio.py: búsqueda por nombre, ordenación, caché y resultado final."""

import pytest

from mcp_gasolineras.cliente_api import ClienteCarburantes
from mcp_gasolineras.modelos import Combustible, Gasolinera, Municipio
from mcp_gasolineras.servicio import (
    LugarNoEncontrado,
    ServicioGasolineras,
    buscar_por_nombre,
    normalizar,
    ordenar_por_precio,
    variantes_nombre,
)

from conftest import MUNICIPIOS_MADRID, ApiFalsa, gasolinera_json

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


async def test_limite_se_ajusta_al_maximo(cliente: ClienteCarburantes) -> None:
    servicio = ServicioGasolineras(cliente)
    r = await servicio.mas_baratas(Combustible.GASOLINA_95, "Madrid", "Las Rozas", limite=999)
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
