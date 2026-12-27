# ⛽ mcp-gasolineras

[![CI](https://github.com/MarioMan575/mcp-gasolineras/actions/workflows/ci.yml/badge.svg)](https://github.com/MarioMan575/mcp-gasolineras/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Servidor **MCP (Model Context Protocol)** que permite a un asistente de IA, como Claude,
consultar los **precios oficiales de los carburantes** en las gasolineras de España.

> **English summary:** an MCP server that lets AI assistants such as Claude query real-time
> fuel prices from Spain's official government API. It finds the cheapest stations and
> compares prices across a province. Built with Python, the MCP SDK, httpx and Pydantic,
> and fully tested with pytest.

Los datos vienen de la API pública del
[Ministerio para la Transición Ecológica](https://geoportalgasolineras.es/), que publica
los precios de todas las gasolineras del país.

## Ejemplo

Con el servidor conectado a Claude Desktop puedes preguntar:

> *¿Dónde echo diésel más barato en Getafe? ¿Me compensa ir a otro pueblo de Madrid?*

Claude decide usar las tools del servidor, recibe datos reales y responde con la
gasolinera concreta, su dirección, su horario y cuánto ahorras llenando el depósito:

![Respuesta de Claude Desktop con las gasolineras más baratas de Getafe y el ahorro de ir a Fuenlabrada](docs/ejemplo-claude.png)

<sub>Respuesta real del 25 de diciembre de 2026 (fragmento).</sub>

## Qué ofrece el servidor

MCP define tres tipos de piezas. Este servidor implementa las tres:

| Tipo | Nombre | Qué hace |
|---|---|---|
| 🔧 Tool | `gasolineras_mas_baratas` | Las gasolineras más baratas de un carburante en un municipio o provincia. |
| 🔧 Tool | `comparar_precios` | Compara el precio de un municipio con el de su provincia y calcula el ahorro por depósito. |
| 📄 Resource | `gasolineras://combustibles` | Lista de carburantes disponibles con su descripción. |
| 📄 Resource | `gasolineras://provincias/{provincia}/municipios` | Municipios de una provincia. |
| 💬 Prompt | `planificar_repostaje` | Plantilla que guía a la IA para recomendar dónde repostar. |

Carburantes: gasolina 95, gasolina 98, diésel, diésel premium y GLP.

### Detalles destacables

- **Búsqueda tolerante de lugares:** ignora tildes y mayúsculas, entiende nombres bilingües
  (`Valencia / València`) y artículos (`Rozas de Madrid (Las)`), y sugiere correcciones
  ante erratas: *"¿Quizás quisiste decir: MADRID?"*.
- **Salida estructurada:** las tools devuelven modelos Pydantic con un esquema JSON,
  así la IA recibe datos tipados y no texto libre.
- **Errores útiles para la IA:** los fallos de la API o los lugares inexistentes llegan
  como mensajes claros, sin exponer trazas internas.
- **Caché y concurrencia:** provincias y municipios se guardan en memoria, y las consultas
  de municipio y provincia se lanzan en paralelo con `asyncio.gather`.

## Arquitectura

```
Claude Desktop ──stdio (JSON-RPC)──▶ server.py ──▶ servicio.py ──▶ cliente_api.py ──HTTPS──▶ API del Ministerio
                                     (MCP)          (lógica)        (httpx)
                                                        │
                                                    modelos.py (Pydantic)
```

| Módulo | Responsabilidad |
|---|---|
| [`server.py`](src/mcp_gasolineras/server.py) | Define tools, resources y prompt con el SDK de MCP. |
| [`servicio.py`](src/mcp_gasolineras/servicio.py) | Lógica: búsqueda de lugares, ordenación, estadísticas y caché. |
| [`cliente_api.py`](src/mcp_gasolineras/cliente_api.py) | Cliente HTTP asíncrono de la API y gestión de errores. |
| [`modelos.py`](src/mcp_gasolineras/modelos.py) | Modelos Pydantic que validan el JSON de la API (números con coma, alias…). |

## Instalación

Requisitos: Python 3.11 o superior y [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/MarioMan575/mcp-gasolineras.git
cd mcp-gasolineras
uv sync
```

### Conectar con Claude Desktop

Añade esto a `claude_desktop_config.json` (en Claude Desktop: *Configuración → Desarrollador →
Editar configuración*) y reinicia la aplicación:

```json
{
  "mcpServers": {
    "gasolineras": {
      "command": "uv",
      "args": ["run", "--directory", "/ruta/a/mcp-gasolineras", "mcp-gasolineras"]
    }
  }
}
```

### Probar con MCP Inspector

```bash
uv run mcp dev src/mcp_gasolineras/server.py
```

### Configuración

| Variable de entorno | Por defecto | Uso |
|---|---|---|
| `GASOLINERAS_API_URL` | `https://energia.serviciosmin.gob.es/ServiciosRESTCarburantes/PreciosCarburantes` | Cambiar la URL base de la API. |

## Desarrollo

```bash
uv run pytest          # tests, sin conexión a internet (API simulada con httpx.MockTransport)
uv run pytest --cov    # tests con informe de cobertura (mínimo exigido: 90 %)
uv run ruff check      # lint
uv run ruff format     # formato
uv run pyright         # comprobación de tipos
```

Los tests cubren cada capa por separado: modelos, cliente HTTP (incluidos timeouts y errores
503), lógica de negocio y el servidor MCP completo usando un cliente MCP en memoria. Un test de
extremo a extremo arranca además el servidor como proceso real por stdio, igual que Claude Desktop.

### CI/CD

| Workflow | Cuándo se ejecuta | Qué hace |
|---|---|---|
| [CI](.github/workflows/ci.yml) | En cada push o pull request a `main` | Lint, formato, tipos y tests con cobertura en Python 3.11, 3.12 y 3.13. |
| [Release](.github/workflows/release.yml) | Al subir una etiqueta `v*` | Repite la CI, construye el paquete, comprueba que se instala y publica una *release* en GitHub. |

Para publicar una versión, actualiza el número con `uv version`, haz commit y sube la etiqueta:

```bash
git tag v0.1.0
git push origin v0.1.0
```

## Tecnologías

Python 3.11 · [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) ·
httpx · Pydantic v2 · pytest + pytest-asyncio + pytest-cov · ruff · pyright · uv · GitHub Actions

## Licencia

[MIT](LICENSE) © Mario Manzanares
