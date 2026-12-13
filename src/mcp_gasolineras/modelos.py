"""Modelos de datos: cómo representamos en Python lo que devuelve la API.

La API del Ministerio devuelve JSON con claves en español, con espacios y tildes
("Precio Gasoleo A", "Rótulo") y números como texto con coma decimal ("1,559").
Estos modelos de Pydantic traducen ese JSON a objetos limpios y tipados:

    JSON:   {"Rótulo": "BALLENOIL", "Precio Gasoleo A": "1,559", ...}
    Python: Gasolinera(rotulo="BALLENOIL", precio_gasoleo_a=1.559, ...)
"""

from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import AliasChoices, BaseModel, BeforeValidator, ConfigDict, Field, field_validator


# ---------------------------------------------------------------------------
# Conversión de números en formato español
# ---------------------------------------------------------------------------
def _numero_es(valor: object) -> float | None:
    """Convierte "1,559" en 1.559 y "" en None (la gasolinera no vende ese carburante)."""
    if valor is None:
        return None
    if isinstance(valor, str):
        valor = valor.strip()
        if valor == "":
            return None
        return float(valor.replace(",", "."))
    if isinstance(valor, int | float):
        return float(valor)  # ya es un número
    raise ValueError(f"No es un número: {valor!r}")


# Tipos reutilizables: "un float que antes de validarse pasa por _numero_es".
Precio = Annotated[float | None, BeforeValidator(_numero_es)]
Coordenada = Annotated[float, BeforeValidator(_numero_es)]


# ---------------------------------------------------------------------------
# Tipos de carburante
# ---------------------------------------------------------------------------
class Combustible(StrEnum):
    """Tipo de carburante: gasolina 95 o 98 (E5), diésel (gasóleo A), diésel premium o GLP."""

    # Este docstring lo lee la IA (va en el esquema de las tools), por eso es para ella.
    # Nota para programadores: cada valor coincide con el nombre del atributo de precio
    # en `Gasolinera`, así `gasolinera.precio(Combustible.DIESEL)` sabe qué campo leer.

    GASOLINA_95 = "gasolina_95"
    GASOLINA_98 = "gasolina_98"
    DIESEL = "diesel"
    DIESEL_PREMIUM = "diesel_premium"
    GLP = "glp"


# ---------------------------------------------------------------------------
# Modelo base común
# ---------------------------------------------------------------------------
class ModeloAPI(BaseModel):
    """Configuración compartida por todos los modelos.

    - validate_by_alias: lee el JSON usando el nombre original de la API ("Rótulo").
    - validate_by_name: permite también crear objetos con el nombre Python (rotulo=...),
      muy útil en los tests.
    - frozen: los objetos son inmutables; nadie puede cambiar un precio por error.
    - Las claves del JSON que no declaramos se ignoran (comportamiento por defecto).
    """

    model_config = ConfigDict(validate_by_alias=True, validate_by_name=True, frozen=True)


# ---------------------------------------------------------------------------
# Modelos de la API
# ---------------------------------------------------------------------------
class Provincia(ModeloAPI):
    """Una provincia (endpoint Listados/Provincias)."""

    # La API escribe mal la clave ("IDPovincia", sin la r) en este listado,
    # pero bien en otros. AliasChoices acepta cualquiera de las dos.
    id: str = Field(validation_alias=AliasChoices("IDPovincia", "IDProvincia"))
    nombre: str = Field(validation_alias="Provincia")
    comunidad: str = Field(validation_alias="CCAA")


class Municipio(ModeloAPI):
    """Un municipio (endpoint Listados/MunicipiosPorProvincia)."""

    id: str = Field(validation_alias="IDMunicipio")
    nombre: str = Field(validation_alias="Municipio")
    provincia: str = Field(validation_alias="Provincia")


class Gasolinera(ModeloAPI):
    """Una estación de servicio con sus precios."""

    id: str = Field(validation_alias="IDEESS")
    rotulo: str = Field(validation_alias="Rótulo")  # marca: Repsol, Cepsa, BALLENOIL...
    direccion: str = Field(validation_alias="Dirección")
    codigo_postal: str = Field(validation_alias="C.P.")
    localidad: str = Field(validation_alias="Localidad")
    municipio: str = Field(validation_alias="Municipio")
    provincia: str = Field(validation_alias="Provincia")
    horario: str = Field(validation_alias="Horario")
    latitud: Coordenada = Field(validation_alias="Latitud")
    longitud: Coordenada = Field(validation_alias="Longitud (WGS84)")

    # Precios en €/litro. None = esa gasolinera no vende ese carburante.
    gasolina_95: Precio = Field(default=None, validation_alias="Precio Gasolina 95 E5")
    gasolina_98: Precio = Field(default=None, validation_alias="Precio Gasolina 98 E5")
    diesel: Precio = Field(default=None, validation_alias="Precio Gasoleo A")
    diesel_premium: Precio = Field(default=None, validation_alias="Precio Gasoleo Premium")
    glp: Precio = Field(default=None, validation_alias="Precio Gases licuados del petróleo")

    def precio(self, combustible: Combustible) -> float | None:
        """Devuelve el precio del carburante indicado, o None si no lo vende."""
        return getattr(self, combustible.value)


class RespuestaPrecios(ModeloAPI):
    """Respuesta completa de los endpoints EstacionesTerrestres/*."""

    fecha: datetime = Field(validation_alias="Fecha")
    gasolineras: list[Gasolinera] = Field(validation_alias="ListaEESSPrecio")
    resultado: str = Field(validation_alias="ResultadoConsulta")

    @field_validator("fecha", mode="before")
    @classmethod
    def _parsear_fecha(cls, valor: object) -> object:
        """La API usa el formato español "01/12/2026 18:16:08"."""
        if isinstance(valor, str):
            return datetime.strptime(valor, "%d/%m/%Y %H:%M:%S")
        return valor
