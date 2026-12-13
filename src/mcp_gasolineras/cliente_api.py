"""Cliente HTTP de la API de precios de carburantes del Ministerio.

Única responsabilidad: hacer peticiones a la API y devolver objetos de `modelos.py`.
No sabe nada de MCP ni toma decisiones (filtrar, ordenar...): eso es de `servicio.py`.
"""

import os
import ssl
from types import TracebackType
from typing import Self, TypeVar

import httpx
from pydantic import ValidationError

from mcp_gasolineras.modelos import Municipio, Provincia, RespuestaPrecios

# "M" representa Provincia o Municipio: así _validar_lista devuelve el tipo correcto.
M = TypeVar("M", Provincia, Municipio)

# Dirección de la API. En diciembre de 2026 el Ministerio dejó de responder en
# sedeaplicaciones.minetur.gob.es (503) y otros proyectos usan esta nueva dirección,
# con las mismas rutas y el mismo JSON. Se puede cambiar sin tocar el código con la
# variable de entorno GASOLINERAS_API_URL.
URL_POR_DEFECTO = "https://energia.serviciosmin.gob.es/ServiciosRESTCarburantes/PreciosCarburantes"
VARIABLE_URL = "GASOLINERAS_API_URL"


def url_api() -> str:
    """URL de la API: la de la variable de entorno si existe; si no, la de por defecto."""
    return os.environ.get(VARIABLE_URL, URL_POR_DEFECTO).rstrip("/")


class ErrorAPI(Exception):
    """La API del Ministerio no respondió o respondió algo que no esperábamos."""


def _contexto_tls() -> ssl.SSLContext:
    """Configuración TLS compatible con el servidor del Ministerio.

    El servidor solo acepta el cifrado AES256-GCM-SHA384 (TLS 1.2, sin forward secrecy),
    que OpenSSL 3 ya no ofrece por defecto. Lo añadimos a una lista de cifrados modernos
    sin desactivar la verificación del certificado.
    """
    contexto = ssl.create_default_context()
    contexto.set_ciphers("ECDHE+AESGCM:ECDHE+CHACHA20:AES256-GCM-SHA384")
    return contexto


class ClienteCarburantes:
    """Cliente asíncrono de la API.

    Uso:
        async with ClienteCarburantes() as cliente:
            provincias = await cliente.obtener_provincias()
    """

    def __init__(
        self,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
        url_base: str | None = None,
    ) -> None:
        # Un único cliente httpx para todas las peticiones: reutiliza la conexión.
        # `transport` solo se usa en los tests: permite sustituir la red por una API falsa.
        self.url_base = url_base or url_api()
        self._http = httpx.AsyncClient(
            base_url=self.url_base,
            timeout=timeout,
            verify=_contexto_tls(),
            transport=transport,
        )

    # --- Context manager: permite "async with" y garantiza cerrar la conexión ---
    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        tipo: type[BaseException] | None,
        error: BaseException | None,
        traza: TracebackType | None,
    ) -> None:
        await self.cerrar()

    async def cerrar(self) -> None:
        await self._http.aclose()

    # --- Métodos públicos: uno por endpoint de la API ---
    async def obtener_provincias(self) -> list[Provincia]:
        datos = await self._get_json("/Listados/Provincias/")
        return self._validar_lista(Provincia, datos)

    async def obtener_municipios(self, id_provincia: str) -> list[Municipio]:
        datos = await self._get_json(f"/Listados/MunicipiosPorProvincia/{id_provincia}")
        return self._validar_lista(Municipio, datos)

    async def precios_por_municipio(self, id_municipio: str) -> RespuestaPrecios:
        return await self._obtener_precios(f"/EstacionesTerrestres/FiltroMunicipio/{id_municipio}")

    async def precios_por_provincia(self, id_provincia: str) -> RespuestaPrecios:
        return await self._obtener_precios(f"/EstacionesTerrestres/FiltroProvincia/{id_provincia}")

    # --- Métodos internos ---
    async def _get_json(self, ruta: str) -> object:
        """Hace un GET y devuelve el JSON. Traduce cualquier fallo de red a ErrorAPI."""
        try:
            respuesta = await self._http.get(ruta)
            respuesta.raise_for_status()  # lanza error si el código HTTP es 4xx o 5xx
            return respuesta.json()
        except httpx.TimeoutException as e:
            raise ErrorAPI("La API del Ministerio no ha respondido a tiempo.") from e
        except httpx.HTTPStatusError as e:
            raise ErrorAPI(
                f"La API del Ministerio respondió con error {e.response.status_code}."
            ) from e
        except (httpx.HTTPError, ValueError) as e:  # ValueError: la respuesta no era JSON
            raise ErrorAPI(f"No se pudo consultar la API del Ministerio: {e}") from e

    async def _obtener_precios(self, ruta: str) -> RespuestaPrecios:
        datos = await self._get_json(ruta)
        try:
            respuesta = RespuestaPrecios.model_validate(datos)
        except ValidationError as e:
            raise ErrorAPI(f"La API devolvió precios con un formato inesperado: {e}") from e
        if respuesta.resultado != "OK":
            raise ErrorAPI(f"La API indicó un problema: {respuesta.resultado}")
        return respuesta

    @staticmethod
    def _validar_lista(modelo: type[M], datos: object) -> list[M]:
        """Convierte una lista JSON en una lista de objetos del modelo indicado."""
        if not isinstance(datos, list):
            raise ErrorAPI("La API devolvió un listado con un formato inesperado.")
        try:
            return [modelo.model_validate(elemento) for elemento in datos]
        except ValidationError as e:
            raise ErrorAPI(f"La API devolvió un listado con un formato inesperado: {e}") from e
