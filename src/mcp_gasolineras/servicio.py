"""Lógica de negocio: buscar lugares por nombre y encontrar las gasolineras más baratas.

Usa `ClienteCarburantes` para obtener datos, pero no sabe nada de HTTP ni de MCP.
"""

import asyncio
import difflib
import re
import statistics
import unicodedata
from collections.abc import Iterable
from datetime import datetime
from typing import Self, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from mcp_gasolineras.cliente_api import ClienteCarburantes, ErrorAPI
from mcp_gasolineras.modelos import (
    Combustible,
    Gasolinera,
    Municipio,
    Provincia,
    RespuestaPrecios,
)

MENSAJE_SIN_PRECIOS = (
    "La API del Ministerio responde, pero ahora mismo no está devolviendo precios "
    "(lista de gasolineras vacía). Es un problema temporal del servicio oficial; "
    "prueba de nuevo más tarde."
)

LIMITE_MAXIMO = 20
LITROS_DEPOSITO = 50  # depósito típico de un turismo, para calcular el ahorro

# "Lugar" es Provincia o Municipio: buscar_por_nombre devuelve el mismo tipo que recibe.
Lugar = TypeVar("Lugar", Provincia, Municipio)


class LugarNoEncontrado(Exception):
    """No existe una provincia o municipio con ese nombre."""


# ---------------------------------------------------------------------------
# Modelos de SALIDA: lo que devolvemos a la IA.
# Son distintos de los modelos de la API (modelos.py): sin alias raros y solo
# con los datos útiles para la respuesta.
# ---------------------------------------------------------------------------
class GasolineraEncontrada(BaseModel):
    """Una gasolinera del resultado, con el precio del carburante buscado."""

    model_config = ConfigDict(frozen=True)

    precio: float = Field(description="Precio del carburante buscado, en €/litro.")
    rotulo: str = Field(description="Marca o nombre de la gasolinera.")
    direccion: str
    codigo_postal: str
    municipio: str
    horario: str
    latitud: float
    longitud: float

    @classmethod
    def desde(cls, gasolinera: Gasolinera, combustible: Combustible) -> Self:
        """Crea el resultado a partir de una Gasolinera de la API."""
        precio = gasolinera.precio(combustible)
        if precio is None:
            raise ValueError(f"La gasolinera {gasolinera.id} no vende {combustible.value}")
        return cls(
            precio=precio,
            rotulo=gasolinera.rotulo,
            direccion=gasolinera.direccion,
            codigo_postal=gasolinera.codigo_postal,
            municipio=gasolinera.municipio,
            horario=gasolinera.horario,
            latitud=gasolinera.latitud,
            longitud=gasolinera.longitud,
        )


class ResultadoBusqueda(BaseModel):
    """Lo que devolvemos al buscar las gasolineras más baratas."""

    model_config = ConfigDict(frozen=True)

    zona: str = Field(description="Municipio o provincia donde se ha buscado.")
    combustible: Combustible
    actualizado: datetime = Field(description="Cuándo actualizó el Ministerio estos precios.")
    total_gasolineras: int = Field(
        description="Cuántas gasolineras de la zona venden este carburante."
    )
    gasolineras: list[GasolineraEncontrada] = Field(
        description="Las más baratas, ordenadas de menor a mayor precio."
    )


class EstadisticasZona(BaseModel):
    """Resumen de precios de un carburante en una zona."""

    model_config = ConfigDict(frozen=True)

    zona: str
    gasolineras: int = Field(description="Cuántas gasolineras venden este carburante en la zona.")
    minimo: float = Field(description="Precio más barato, en €/litro.")
    media: float = Field(description="Precio medio, en €/litro.")
    maximo: float = Field(description="Precio más caro, en €/litro.")


class ComparacionPrecios(BaseModel):
    """Precios de un municipio comparados con los de toda su provincia."""

    model_config = ConfigDict(frozen=True)

    combustible: Combustible
    actualizado: datetime = Field(description="Cuándo actualizó el Ministerio estos precios.")
    municipio: EstadisticasZona | None = Field(
        description="Estadísticas del municipio. None si allí nadie vende este carburante."
    )
    provincia: EstadisticasZona
    mas_barata_provincia: GasolineraEncontrada = Field(
        description="La gasolinera más barata de toda la provincia."
    )
    ahorro_vs_minimo: float | None = Field(
        description=(
            f"Euros que se ahorran llenando {LITROS_DEPOSITO} litros en la más barata de la "
            "provincia en vez de en la más barata del municipio. Es el dato que indica si compensa "
            "ir a otro municipio (sin contar el viaje). None si no hay datos del municipio."
        )
    )
    ahorro_vs_media: float | None = Field(
        description=(
            f"Euros que se ahorran llenando {LITROS_DEPOSITO} litros en la más barata de la "
            "provincia en vez de a precio medio del municipio. None si no hay datos del municipio."
        )
    )


# ---------------------------------------------------------------------------
# Funciones puras (sin red): fáciles de probar con tests
# ---------------------------------------------------------------------------
def normalizar(texto: str) -> str:
    """Quita tildes, pasa a minúsculas y une espacios.

    Ejemplo: "  Alcalá  de HENARES" -> "alcala de henares".
    """
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )
    return " ".join(sin_tildes.casefold().split())


_ARTICULO_FINAL = re.compile(r"^(?P<base>.+?)\s*\((?P<articulo>[^)]+)\)$")


def variantes_nombre(nombre_oficial: str) -> set[str]:
    """Formas en que alguien puede escribir un nombre oficial de la API.

    "Rozas de Madrid (Las)" -> {"rozas de madrid (las)", "rozas de madrid", "las rozas de madrid"}
    "VALENCIA / VALÈNCIA"   -> {..., "valencia"}
    "Alcúdia (l')"          -> {..., "l'alcudia"}
    """
    variantes: set[str] = set()
    for parte in nombre_oficial.split("/"):  # nombres bilingües
        parte = parte.strip()
        variantes.add(normalizar(parte))
        coincidencia = _ARTICULO_FINAL.match(parte)
        if coincidencia:
            base, articulo = coincidencia["base"], coincidencia["articulo"]
            separador = "" if articulo.endswith("'") else " "
            variantes.add(normalizar(base))
            variantes.add(normalizar(f"{articulo}{separador}{base}"))
    return variantes


def buscar_por_nombre(nombre: str, candidatos: Iterable[Lugar]) -> Lugar:
    """Busca un lugar por nombre ignorando tildes, mayúsculas y la posición del artículo."""
    buscado = normalizar(nombre)
    indice: dict[str, Lugar] = {}
    for candidato in candidatos:
        for variante in variantes_nombre(candidato.nombre):
            indice.setdefault(variante, candidato)

    # 1. Coincidencia exacta: "alcala de henares"
    if buscado in indice:
        return indice[buscado]

    # 2. Nombre abreviado: "las rozas" -> "las rozas de madrid" (solo si no hay ambigüedad)
    por_prefijo = {c.nombre: c for v, c in indice.items() if v.startswith(buscado + " ")}
    if len(por_prefijo) == 1:
        return next(iter(por_prefijo.values()))
    if len(por_prefijo) > 1:
        opciones = ", ".join(sorted(por_prefijo)[:5])
        raise LugarNoEncontrado(f"'{nombre}' es ambiguo. ¿Cuál de estos?: {opciones}")

    # 3. Errata: sugerir nombres parecidos
    parecidos = difflib.get_close_matches(buscado, indice.keys(), n=3, cutoff=0.75)
    sugerencias = sorted({indice[p].nombre for p in parecidos})
    mensaje = f"No se encontró '{nombre}'."
    if sugerencias:
        mensaje += f" ¿Quizás quisiste decir: {', '.join(sugerencias)}?"
    raise LugarNoEncontrado(mensaje)


def ordenar_por_precio(
    gasolineras: Iterable[Gasolinera], combustible: Combustible
) -> list[Gasolinera]:
    """Gasolineras que venden ese carburante, de la más barata a la más cara."""
    # Parejas (precio, gasolinera) solo si hay precio: así pyright sabe que no es None.
    con_precio = [(p, g) for g in gasolineras if (p := g.precio(combustible)) is not None]
    return [g for _, g in sorted(con_precio, key=lambda par: par[0])]


def calcular_estadisticas(
    zona: str, gasolineras: Iterable[Gasolinera], combustible: Combustible
) -> EstadisticasZona | None:
    """Mínimo, media y máximo del carburante. None si ninguna gasolinera lo vende."""
    precios = [p for g in gasolineras if (p := g.precio(combustible)) is not None]
    if not precios:
        return None
    return EstadisticasZona(
        zona=zona,
        gasolineras=len(precios),
        minimo=min(precios),
        media=round(statistics.mean(precios), 3),
        maximo=max(precios),
    )


# ---------------------------------------------------------------------------
# Servicio (usa la API a través del cliente)
# ---------------------------------------------------------------------------
class ServicioGasolineras:
    """Punto de entrada de la lógica de negocio que usarán las tools MCP."""

    def __init__(self, cliente: ClienteCarburantes) -> None:
        self._cliente = cliente
        # Caché en memoria: provincias y municipios casi nunca cambian.
        # Los precios NO se cachean: cambian varias veces al día.
        self._provincias: list[Provincia] | None = None
        self._municipios: dict[str, list[Municipio]] = {}

    async def provincias(self) -> list[Provincia]:
        if self._provincias is None:
            self._provincias = await self._cliente.obtener_provincias()
        return self._provincias

    async def municipios(self, id_provincia: str) -> list[Municipio]:
        if id_provincia not in self._municipios:
            self._municipios[id_provincia] = await self._cliente.obtener_municipios(id_provincia)
        return self._municipios[id_provincia]

    async def buscar_provincia(self, nombre: str) -> Provincia:
        return buscar_por_nombre(nombre, await self.provincias())

    async def buscar_municipio(self, nombre: str, provincia: str) -> Municipio:
        prov = await self.buscar_provincia(provincia)
        return buscar_por_nombre(nombre, await self.municipios(prov.id))

    async def _precios_provincia(self, id_provincia: str) -> RespuestaPrecios:
        """Precios de una provincia. Una lista vacía significa que la API falla.

        Un municipio pequeño puede no tener gasolineras, pero una provincia siempre
        tiene muchas. Si llega vacía, el problema es del servicio oficial.
        """
        respuesta = await self._cliente.precios_por_provincia(id_provincia)
        if not respuesta.gasolineras:
            raise ErrorAPI(MENSAJE_SIN_PRECIOS)
        return respuesta

    async def mas_baratas(
        self,
        combustible: Combustible,
        provincia: str,
        municipio: str | None = None,
        limite: int = 5,
    ) -> ResultadoBusqueda:
        """Las gasolineras más baratas de un municipio, o de la provincia si no hay municipio."""
        limite = max(1, min(limite, LIMITE_MAXIMO))

        if municipio:
            muni = await self.buscar_municipio(municipio, provincia)
            respuesta = await self._cliente.precios_por_municipio(muni.id)
            zona = f"{muni.nombre} ({muni.provincia})"
            if not respuesta.gasolineras:
                # ¿El municipio no tiene gasolineras o la API falla? Lo comprueba
                # la provincia: si también está vacía, lanza ErrorAPI.
                prov = await self.buscar_provincia(provincia)
                await self._precios_provincia(prov.id)
        else:
            prov = await self.buscar_provincia(provincia)
            respuesta = await self._precios_provincia(prov.id)
            zona = f"provincia de {prov.nombre}"

        ordenadas = ordenar_por_precio(respuesta.gasolineras, combustible)
        return ResultadoBusqueda(
            zona=zona,
            combustible=combustible,
            actualizado=respuesta.fecha,
            total_gasolineras=len(ordenadas),
            gasolineras=[GasolineraEncontrada.desde(g, combustible) for g in ordenadas[:limite]],
        )

    async def comparar(
        self, combustible: Combustible, provincia: str, municipio: str
    ) -> ComparacionPrecios:
        """Compara los precios de un municipio con los de toda su provincia."""
        muni = await self.buscar_municipio(municipio, provincia)
        prov = await self.buscar_provincia(provincia)

        # Las dos peticiones son independientes: las lanzamos a la vez en lugar de una
        # detrás de otra. asyncio.gather espera a que terminen ambas.
        precios_muni, precios_prov = await asyncio.gather(
            self._cliente.precios_por_municipio(muni.id),
            self._precios_provincia(prov.id),
        )

        stats_prov = calcular_estadisticas(
            f"provincia de {prov.nombre}", precios_prov.gasolineras, combustible
        )
        if stats_prov is None:
            raise LugarNoEncontrado(
                f"Ninguna gasolinera de la provincia de {prov.nombre} vende {combustible.value}."
            )
        stats_muni = calcular_estadisticas(muni.nombre, precios_muni.gasolineras, combustible)
        mas_barata = ordenar_por_precio(precios_prov.gasolineras, combustible)[0]

        ahorro_vs_minimo = ahorro_vs_media = None
        if stats_muni is not None:
            ahorro_vs_minimo = round((stats_muni.minimo - stats_prov.minimo) * LITROS_DEPOSITO, 2)
            ahorro_vs_media = round((stats_muni.media - stats_prov.minimo) * LITROS_DEPOSITO, 2)

        return ComparacionPrecios(
            combustible=combustible,
            actualizado=precios_prov.fecha,
            municipio=stats_muni,
            provincia=stats_prov,
            mas_barata_provincia=GasolineraEncontrada.desde(mas_barata, combustible),
            ahorro_vs_minimo=ahorro_vs_minimo,
            ahorro_vs_media=ahorro_vs_media,
        )
