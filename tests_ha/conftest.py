import pytest
from homeassistant.setup import async_setup_component

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
async def auto_enable_custom_integrations(hass, enable_custom_integrations):
    # O agente depende de conversation, que depende do componente homeassistant.
    assert await async_setup_component(hass, "homeassistant", {})
    yield
