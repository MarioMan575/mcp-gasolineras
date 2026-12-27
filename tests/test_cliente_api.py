"""Tests de cliente_api.py: peticiones y gestión de errores, con la API falsa."""

import httpx
import pytest
from conftest import ApiFalsa

from mcp_gasolineras.cliente_api import (
    URL_POR_DEFECTO,
    VARIABLE_URL,
    ClienteCarburantes,
    ErrorAPI,
)


# --- URL configurable ---
async def test_url_por_defecto() -> None:
    async with ClienteCarburantes() as cliente:
        assert cliente.url_base == URL_POR_DEFECTO


async def test_url_desde_variable_de_entorno(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(VARIABLE_URL, "https://otra-api.example/Carburantes/")
    async with ClienteCarburantes() as cliente:
        assert cliente.url_base == "https://otra-api.example/Carburantes"  # sin "/" final


async def test_peticion_usa_la_url_configurada(monkeypatch: pytest.MonkeyPatch) -> None:
    pedidas: list[str] = []

    def apuntar(request: httpx.Request) -> httpx.Response:
        pedidas.append(str(request.url))
        return httpx.Response(200, json=[])

    monkeypatch.setenv(VARIABLE_URL, "https://otra-api.example/Carburantes")
    async with ClienteCarburantes(transport=httpx.MockTransport(apuntar)) as cliente:
        await cliente.obtener_provincias()
    assert pedidas == ["https://otra-api.example/Carburantes/Listados/Provincias/"]


async def test_obtener_provincias(cliente: ClienteCarburantes) -> None:
    provincias = await cliente.obtener_provincias()
    assert [p.nombre for p in provincias] == ["MADRID", "VALENCIA / VALÈNCIA"]


async def test_obtener_municipios(cliente: ClienteCarburantes, api_falsa: ApiFalsa) -> None:
    municipios = await cliente.obtener_municipios("28")
    assert len(municipios) == 5
    assert api_falsa.peticiones == ["/Listados/MunicipiosPorProvincia/28"]


async def test_precios_por_municipio(cliente: ClienteCarburantes) -> None:
    respuesta = await cliente.precios_por_municipio("4400")
    assert len(respuesta.gasolineras) == 4


# --- Errores: con un transporte que siempre responde lo mismo ---
def cliente_que_responde(respuesta: httpx.Response) -> ClienteCarburantes:
    return ClienteCarburantes(transport=httpx.MockTransport(lambda request: respuesta))


async def test_error_http_se_convierte_en_error_api() -> None:
    async with cliente_que_responde(httpx.Response(503)) as cliente:
        with pytest.raises(ErrorAPI, match="503"):
            await cliente.obtener_provincias()


async def test_respuesta_que_no_es_json() -> None:
    async with cliente_que_responde(
        httpx.Response(200, text="<html>mantenimiento</html>")
    ) as cliente:
        with pytest.raises(ErrorAPI):
            await cliente.obtener_provincias()


async def test_resultado_distinto_de_ok() -> None:
    cuerpo = {"Fecha": "07/12/2026 10:30:00", "ListaEESSPrecio": [], "ResultadoConsulta": "ERROR"}
    async with cliente_que_responde(httpx.Response(200, json=cuerpo)) as cliente:
        with pytest.raises(ErrorAPI, match="ERROR"):
            await cliente.precios_por_municipio("4400")


async def test_timeout_se_convierte_en_error_api() -> None:
    def tarda_demasiado(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("sin respuesta", request=request)

    async with ClienteCarburantes(transport=httpx.MockTransport(tarda_demasiado)) as cliente:
        with pytest.raises(ErrorAPI, match="a tiempo"):
            await cliente.obtener_provincias()


@pytest.mark.parametrize("cuerpo", [{"error": "x"}, [{"campo": "desconocido"}]])
async def test_listado_con_formato_inesperado(cuerpo: object) -> None:
    async with cliente_que_responde(httpx.Response(200, json=cuerpo)) as cliente:
        with pytest.raises(ErrorAPI, match="listado con un formato inesperado"):
            await cliente.obtener_provincias()


async def test_precios_con_formato_inesperado() -> None:
    async with cliente_que_responde(httpx.Response(200, json={"campo": "desconocido"})) as cliente:
        with pytest.raises(ErrorAPI, match="precios con un formato inesperado"):
            await cliente.precios_por_provincia("28")
