"""Tests de modelos.py: que el JSON de la API se convierte bien en objetos Python."""

from datetime import datetime

import pytest
from conftest import gasolinera_json, respuesta_precios
from pydantic import ValidationError

from mcp_gasolineras.modelos import (
    Combustible,
    Gasolinera,
    Provincia,
    RespuestaPrecios,
    _numero_es,
)


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [
        ("1,559", 1.559),
        ("  1,559  ", 1.559),
        ("", None),
        ("   ", None),
        (1.6, 1.6),
        (None, None),
    ],
)
def test_numero_es(entrada: object, esperado: float | None) -> None:
    assert _numero_es(entrada) == esperado


@pytest.mark.parametrize("entrada", ["abc", ["1,5"]])
def test_numero_es_rechaza_lo_que_no_es_un_numero(entrada: object) -> None:
    with pytest.raises(ValueError):
        _numero_es(entrada)


def test_gasolinera_desde_json_de_la_api() -> None:
    g = Gasolinera.model_validate(gasolinera_json("7", "ALCAMPO", "Madrid", diesel="1,459"))

    assert g.id == "7"
    assert g.rotulo == "ALCAMPO"
    assert g.diesel == 1.459
    assert g.gasolina_95 is None  # "" -> no vende
    assert g.glp is None  # la clave ni siquiera viene en el JSON
    assert g.latitud == pytest.approx(40.416775)


def test_gasolinera_sin_coordenadas_es_un_error() -> None:
    datos = gasolinera_json("7", "ALCAMPO", "Madrid") | {"Latitud": ""}
    with pytest.raises(ValidationError, match="Latitud"):  # Pydantic usa el nombre de la API
        Gasolinera.model_validate(datos)


def test_gasolinera_es_inmutable() -> None:
    g = Gasolinera.model_validate(gasolinera_json("7", "ALCAMPO", "Madrid", diesel="1,459"))
    with pytest.raises(ValidationError):
        g.diesel = 0.5  # type: ignore[misc]


@pytest.mark.parametrize("combustible", list(Combustible))
def test_cada_combustible_corresponde_a_un_campo(combustible: Combustible) -> None:
    """Protege el truco de precio(): los valores del enum deben ser campos de Gasolinera."""
    assert combustible.value in Gasolinera.model_fields


def test_precio_devuelve_el_carburante_pedido() -> None:
    g = Gasolinera.model_validate(
        gasolinera_json("7", "X", "Madrid", diesel="1,459", gasolina_95="1,399")
    )
    assert g.precio(Combustible.DIESEL) == 1.459
    assert g.precio(Combustible.GASOLINA_95) == 1.399
    assert g.precio(Combustible.GLP) is None


@pytest.mark.parametrize("clave", ["IDPovincia", "IDProvincia"])
def test_provincia_acepta_la_errata_de_la_api(clave: str) -> None:
    p = Provincia.model_validate({clave: "28", "Provincia": "MADRID", "CCAA": "Madrid"})
    assert p.id == "28"


def test_respuesta_precios_convierte_la_fecha_espanola() -> None:
    r = RespuestaPrecios.model_validate(respuesta_precios([gasolinera_json("1", "X", "Madrid")]))
    assert r.fecha == datetime(2026, 12, 7, 10, 30, 0)
    assert r.resultado == "OK"
    assert len(r.gasolineras) == 1
