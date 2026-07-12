# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vaisala WXT weather transmitter driver (ASCII automatic messages)."""

import math
import re
from datetime import UTC, datetime

import serial
from chimera.instruments.weatherstation import WeatherStationBase
from chimera.interfaces.weatherstation import (
    WeatherHumidity,
    WeatherPressure,
    WeatherRain,
    WeatherTemperature,
    WeatherWind,
)

regex_header = re.compile(r"(?P<id_station>[0-9]+)(T|R)+(?P<id_msg>.+?),")
regex_data = re.compile(r"(?P<type>[A-Z][a-z])=+(?P<value>.+?(,|$))")
regex_eol = re.compile(r"(,|\r)$")

# Pressure unit suffix (last char of the value) -> factor to Pascal.
# From Vaisala WXT520 manual (M210906EN-C), page 70.
_PRESSURE_TO_PA = {
    "H": 100.0,  # hectopascal
    "P": 1.0,  # pascal
    "B": 1.0e5,  # bar
    "M": 133.322,  # mmHg
    "I": 3386.389,  # inHg
}

# Wind speed unit suffix -> factor to meters per second.
_WIND_SPEED_TO_MS = {
    "M": 1.0,  # m/s
    "K": 1.0 / 3.6,  # km/h
    "S": 0.44704,  # mph
    "N": 0.514444,  # knots
}


class Vaisala(
    WeatherStationBase,
    WeatherTemperature,
    WeatherHumidity,
    WeatherPressure,
    WeatherWind,
    WeatherRain,
):
    __config__ = {
        "model": "Vaisala weather transmitter WXT520",
        "device": "/dev/ttyUSB0",
        "id_station": 0,
    }

    def __init__(self):
        WeatherStationBase.__init__(self)
        self._serial = None
        self._data = {}

    def __start__(self):
        """Open the serial line and poll the transmitter every 10 seconds."""
        self._serial = serial.serial_for_url(self["device"], baudrate=19200, timeout=0)
        self.set_hz(1 / 10.0)

    def __stop__(self):
        if self._serial is not None:
            self._serial.flush()
            self._serial.close()

    def control(self):
        self.log.debug("Reading Vaisala serial line.")
        for line in self._serial.readlines():
            line = line.decode("latin-1")
            self.log.debug(f"Updating: {line!r}")
            self.update_data(line)
        return True

    def get_header(self, line):
        return [m.groupdict() for m in regex_header.finditer(line)][0]

    def get_data(self, line):
        return {m[0]: regex_eol.sub("", m[1]) for m in regex_data.findall(line)}

    def update_data(self, line):
        header = self.get_header(line)
        if int(header["id_station"]) != self["id_station"]:
            return
        data = self.get_data(line)
        data["obs_time"] = datetime.now(UTC)
        self._data[header["id_msg"]] = data

    def get_last_measurement_time(self):
        times = [msg["obs_time"] for msg in self._data.values() if "obs_time" in msg]
        if not times:
            return None
        return max(times).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]

    def temperature(self):
        raw = self._data["2"]["Ta"]
        value, unit = float(raw[:-1]), raw[-1]
        if unit == "F":
            return (value - 32.0) * 5.0 / 9.0
        return value

    def humidity(self):
        return float(self._data["2"]["Ua"][:-1])

    def pressure(self):
        raw = self._data["2"]["Pa"]
        value, unit = float(raw[:-1]), raw[-1]
        return value * _PRESSURE_TO_PA[unit]

    def wind_speed(self):
        raw = self._data["1"]["Sm"]
        value, unit = float(raw[:-1]), raw[-1]
        return value * _WIND_SPEED_TO_MS[unit]

    def wind_direction(self):
        return float(self._data["1"]["Dm"][:-1])

    def dew_point(self):
        """
        Dew point in Celsius via the Arden Buck equation
        (https://en.wikipedia.org/wiki/Dew_point).
        """
        b, c, d = 18.678, 257.14, 235.5
        temp, rh = self.temperature(), self.humidity()
        gamma = math.log(rh / 100.0 * math.exp((b - temp / d) * (temp / (c + temp))))
        return c * gamma / (b - gamma)

    def rain_rate(self):
        # The automatic weather messages parsed here do not carry a rain-rate
        # field, so there is nothing to report.
        return float("nan")

    def is_raining(self):
        return False
