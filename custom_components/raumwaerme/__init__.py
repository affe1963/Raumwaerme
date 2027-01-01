"""Raumwärme: observation and optional room-local setpoint synchronization."""
from .const import PLATFORMS

async def async_setup_entry(hass, entry):
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True

async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

async def async_setup(hass,config):
    from .editor_api import register
    register(hass)
    # Load the editor even when opening Settings before the first dashboard.
    if "frontend" in hass.config.components:
        try:
            from homeassistant.components.frontend import add_extra_js_url
            add_extra_js_url(hass, "/local/raumwaerme.js?v=24rc01")
        except (ImportError, KeyError, TypeError, AttributeError):
            import logging
            logging.getLogger(__name__).warning("Dev024: Standardformular aktiv", exc_info=True)
    return True
