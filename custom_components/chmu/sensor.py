"""Sensor platform for ČHMÚ Weather integration."""

import logging

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    UnitOfPrecipitationDepth,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import ChmuConfigEntry
from .alerts import LEVEL_NONE, LEVELS, active_events, highest_level
from .const import (
    CONF_STATION_ELEMENTS,
    CONF_STATION_ID,
    CONF_STATION_NAME,
    DOMAIN,
)
from .rain import rain_today
from .warning_entity import ChmuWarningEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ChmuConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up ČHMÚ sensors from a config entry."""
    coordinator = entry.runtime_data.coordinator
    station_id = entry.data[CONF_STATION_ID]
    station_name = entry.data.get(CONF_STATION_NAME, f"Station {station_id}")

    # Automatic stations measure only a subset of elements (many report
    # precipitation only). Entries created before this was tracked have no
    # element list, so fall back to creating every sensor.
    supported = entry.data.get(CONF_STATION_ELEMENTS)
    if not supported:
        supported = list(SENSOR_TYPES)

    sensors = [
        sensor_class(coordinator, entry, station_id, station_name)
        for key, sensor_class in SENSOR_TYPES.items()
        if key in supported
    ]

    # The text forecast is issued for the whole country, not per station.
    sensors.append(
        ChmuWeatherDescriptionSensor(coordinator, entry, station_id, station_name)
    )

    warnings_coordinator = entry.runtime_data.warnings_coordinator
    sensors.append(ChmuWarningLevelSensor(warnings_coordinator, entry))
    sensors.append(ChmuActiveWarningsSensor(warnings_coordinator, entry))

    async_add_entities(sensors)


class ChmuSensorBase(CoordinatorEntity, SensorEntity):
    """Base class for ČHMÚ sensors."""

    def __init__(self, coordinator, entry, station_id, station_name):
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._station_id = station_id
        self._station_name = station_name
        self._attr_has_entity_name = True

    @property
    def device_info(self):
        """Return device information."""
        return {
            "identifiers": {(DOMAIN, self._station_id)},
            "name": self._station_name,
            "manufacturer": "ČHMÚ",
            "model": f"Weather Station {self._station_id}",
            "configuration_url": "https://opendata.chmi.cz",
        }

    @property
    def extra_state_attributes(self):
        """Expose when the value was measured, not when it was written.

        Home Assistant stamps a state with the time the poll wrote it, which
        for a polled sensor is not when the measurement was taken. During the
        nightly publishing gap the reading legitimately comes from the previous
        UTC day, so the real time has to be visible somewhere.
        """
        if not self.coordinator.data:
            return None

        measured_at = self.coordinator.data.get("timestamp")
        return {"measured_at": measured_at} if measured_at else None


class ChmuTemperatureSensor(ChmuSensorBase):
    """Temperature sensor."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_translation_key = "temperature"
    _attr_icon = "mdi:thermometer"

    @property
    def unique_id(self):
        """Return unique ID."""
        return f"{self._station_id}_temperature"

    @property
    def native_value(self):
        """Return the state."""
        if self.coordinator.data:
            value = self.coordinator.data.get("temperature")
            return value if value not in (None, "", []) else None
        return None


class ChmuHumiditySensor(ChmuSensorBase):
    """Humidity sensor."""

    _attr_device_class = SensorDeviceClass.HUMIDITY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_translation_key = "humidity"
    _attr_icon = "mdi:water-percent"

    @property
    def unique_id(self):
        """Return unique ID."""
        return f"{self._station_id}_humidity"

    @property
    def native_value(self):
        """Return the state."""
        if self.coordinator.data:
            value = self.coordinator.data.get("humidity")
            return value if value not in (None, "", []) else None
        return None


class ChmuPressureSensor(ChmuSensorBase):
    """Pressure sensor."""

    _attr_device_class = SensorDeviceClass.PRESSURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPressure.HPA
    _attr_translation_key = "pressure"
    _attr_icon = "mdi:gauge"

    @property
    def unique_id(self):
        """Return unique ID."""
        return f"{self._station_id}_pressure"

    @property
    def native_value(self):
        """Return the state."""
        if self.coordinator.data:
            value = self.coordinator.data.get("pressure")
            return value if value not in (None, "", []) else None
        return None


class ChmuPrecipitationSensor(ChmuSensorBase):
    """Rain since local midnight.

    ČHMÚ publishes the amount fallen in each 10 minutes. Showing the newest
    row as a TOTAL_INCREASING state made Home Assistant count only the rises
    between them, a fraction of the real rainfall, so the state is the day's
    total, which is what that state class means.
    """

    _attr_device_class = SensorDeviceClass.PRECIPITATION
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfPrecipitationDepth.MILLIMETERS
    _attr_translation_key = "precipitation"
    _attr_icon = "mdi:weather-rainy"

    @property
    def unique_id(self):
        """Return unique ID."""
        return f"{self._station_id}_precipitation"

    @property
    def native_value(self):
        """Return the state."""
        if self.coordinator.data:
            return rain_today(
                self.coordinator.data.get("rain", []), dt_util.get_default_time_zone()
            )
        return None

    @property
    def extra_state_attributes(self):
        """Add the newest 10 minute amount, which used to be the state."""
        attrs = super().extra_state_attributes
        if attrs is None:
            return None
        return {
            **attrs,
            "last_10_minutes": self.coordinator.data.get("precipitation"),
        }


class ChmuWindSpeedSensor(ChmuSensorBase):
    """Wind speed sensor."""

    _attr_device_class = SensorDeviceClass.WIND_SPEED
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfSpeed.METERS_PER_SECOND
    _attr_translation_key = "wind_speed"
    _attr_icon = "mdi:weather-windy"

    @property
    def unique_id(self):
        """Return unique ID."""
        return f"{self._station_id}_wind_speed"

    @property
    def native_value(self):
        """Return the state."""
        if self.coordinator.data:
            value = self.coordinator.data.get("wind_speed")
            return value if value not in (None, "", []) else None
        return None


class ChmuWindDirectionSensor(ChmuSensorBase):
    """Wind direction sensor."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "°"
    _attr_translation_key = "wind_direction"
    _attr_icon = "mdi:compass"

    @property
    def unique_id(self):
        """Return unique ID."""
        return f"{self._station_id}_wind_direction"

    @property
    def native_value(self):
        """Return the state."""
        if self.coordinator.data:
            value = self.coordinator.data.get("wind_direction")
            return value if value not in (None, "", []) else None
        return None


class ChmuWeatherDescriptionSensor(ChmuSensorBase):
    """Weather description sensor from CHMI text forecast."""

    _MAX_STATE_LENGTH = 255
    _attr_translation_key = "weather_description"
    _attr_icon = "mdi:text-box-outline"

    @property
    def unique_id(self):
        """Return unique ID."""
        return f"{self._station_id}_weather_description"

    @property
    def native_value(self):
        """Return the state."""
        value = self._description_value()
        if value is None:
            return None
        if len(value) <= self._MAX_STATE_LENGTH:
            return value
        return f"{value[: self._MAX_STATE_LENGTH - 3]}..."

    @property
    def extra_state_attributes(self):
        """Return extra state attributes."""
        if not self.coordinator.data:
            return None

        attrs = {}
        description = self._description_value()
        if description and len(description) > self._MAX_STATE_LENGTH:
            attrs["full_text"] = description

        updated_at = self.coordinator.data.get("weather_description_timestamp")
        if updated_at:
            attrs["forecast_updated_at"] = updated_at

        return attrs or None

    def _description_value(self):
        """Return normalized description text or None."""
        if not self.coordinator.data:
            return None
        value = self.coordinator.data.get("weather_description")
        if not isinstance(value, str):
            return None
        value = value.strip()
        return value or None


SENSOR_TYPES = {
    "temperature": ChmuTemperatureSensor,
    "humidity": ChmuHumiditySensor,
    "pressure": ChmuPressureSensor,
    "precipitation": ChmuPrecipitationSensor,
    "wind_speed": ChmuWindSpeedSensor,
    "wind_direction": ChmuWindDirectionSensor,
}


class ChmuWarningLevelSensor(ChmuWarningEntity, SensorEntity):
    """The highest ČHMÚ warning level in force for the station's ORP.

    The colours are ČHMÚ's own: yellow (nízký stupeň nebezpečí), orange
    (vysoký) and red (extrémní). The warnings themselves are on the binary
    sensor.
    """

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [LEVEL_NONE, *LEVELS]
    _attr_translation_key = "warning_level"
    _attr_icon = "mdi:alert-outline"

    def __init__(self, coordinator, entry):
        """Initialize the sensor."""
        super().__init__(coordinator, entry, "warning_level")

    @property
    def native_value(self):
        """Return the level."""
        if self.coordinator.data is None:
            return None
        return highest_level(self.warnings, self.now())


class ChmuActiveWarningsSensor(ChmuWarningEntity, SensorEntity):
    """What the warnings in force are about, in ČHMÚ's words.

    The binary sensor and the level say that there is a warning and how bad it
    is; this says what it is - "Ledovka", "Silný vítr" - where the device page,
    history and an entity card show it without a template. Several warnings
    are joined most severe first.
    """

    _attr_translation_key = "active_warnings"
    _attr_icon = "mdi:alert-circle-outline"
    _MAX_STATE_LENGTH = 255

    def __init__(self, coordinator, entry):
        """Initialize the sensor."""
        super().__init__(coordinator, entry, "active_warnings")

    @property
    def native_value(self):
        """Return the names of the warnings in force."""
        if self.coordinator.data is None:
            return None
        events = active_events(self.warnings, self.now())
        if not events:
            czech = self.hass.config.language.lower().startswith("cs")
            return "Žádná výstraha" if czech else "No warning"
        value = ", ".join(events)
        if len(value) <= self._MAX_STATE_LENGTH:
            return value
        return f"{value[: self._MAX_STATE_LENGTH - 1]}…"
