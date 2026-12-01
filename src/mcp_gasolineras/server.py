"""Servidor MCP de precios de carburantes en España.

Por ahora solo tiene una tool de prueba para comprobar que todo funciona.
"""

from mcp.server.mcpserver import MCPServer

# 1. Creamos el servidor. El nombre es lo que verá el cliente (VS Code, Claude...).
mcp = MCPServer(
    name="gasolineras",
    instructions="Consulta precios de carburantes en las gasolineras de España.",
)


# 2. Registramos una tool con el decorador @mcp.tool().
#    - El nombre de la función es el nombre de la tool.
#    - Los type hints (nombre: str) definen los parámetros que acepta.
#    - El docstring es la descripción que lee la IA para decidir cuándo usarla.
@mcp.tool()
def saludar(nombre: str) -> str:
    """Saluda a una persona por su nombre. Tool de prueba."""
    return f"¡Hola, {nombre}! El servidor MCP de gasolineras funciona."


def main() -> None:
    # 3. Arrancamos el servidor usando stdio: el cliente lanza este proceso
    #    y se comunica con él mediante la entrada y la salida estándar (JSON-RPC).
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
