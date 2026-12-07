from __future__ import annotations

from src.extension import ExtensionEngine
from src.extension import ToolCog

from src.utils import Logger, ToolType
from src.utils.weather_utils import get_city_current_weather

cog: ToolCog[ToolType] = ToolCog("weather_tool_cog")

@cog.tool()
def get_current_weather(city: str) -> str:
    """Retrieve current weather for a city via the real Open-Meteo API."""
    return get_city_current_weather(city)

# -- Setup --
def setup(engine: ExtensionEngine[ToolType]):
    engine.add_cog(cog)


if __name__ == "__main__":
    cog.show()
