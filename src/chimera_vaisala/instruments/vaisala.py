# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vaisala WXT weather transmitter driver (ASCII automatic messages)."""

import math
import re
from datetime import UTC, datetime, timedelta

import serial
from chimera.instruments.weatherstation import WeatherStationBase
from chimera.interfaces.weatherstation import (
    WeatherHumidity,
    WeatherPressure,
    WeatherRain,
    WeatherTemperature,
    WeatherWind,
)

# "0R2,Ta=21.4C,Ua=55.0P,Pa=1010.0H": station 0, message 2, then value + unit.
regex_header = re.compile(r"(?P<id_station>[0-9]+)R(?P<id_msg>[0-9]),")
regex_field = re.compile(
    r"(?P<name>[A-Z][a-z])=(?P<value>[-+]?\d+(\.\d+)?)(?P<unit>[A-Za-z#])"
)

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

# Rain intensity unit suffix -> factor to mm/h.
_RAIN_RATE_TO_MM_H = {
    "M": 1.0,  # mm/h
    "I": 25.4,  # in/h
}

# R3 is polled every cycle, so an older one means the transmitter stopped answering
RAIN_MAX_AGE = timedelta(seconds=60)

_NO_VALUE = (math.nan, "#")


def parse_message(line):
    """
    Split one data message into (station, message id, fields), where fields maps
    a name to (value, unit). A "#" unit marks an invalid value (manual, page 70),
    stored as NaN. Raises ValueError if the line is not a data message.
    """
    line = line.strip()
    header = regex_header.match(line)
    if header is None:
        raise ValueError(f"not a data message: {line!r}")
    fields = {}
    for text in line.split(",")[1:]:
        field = regex_field.fullmatch(text)
        if field is None:
            continue  # e.g. the alphanumeric Id field of R5
        unit = field["unit"]
        value = math.nan if unit == "#" else float(field["value"])
        fields[field["name"]] = (value, unit)
    return int(header["id_station"]), header["id_msg"], fields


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
        self._buffer = b""
        self._data = {}

    def __start__(self):
        """Open the serial line and poll the transmitter every 10 seconds."""
        self._serial = serial.serial_for_url(self["device"], baudrate=19200, timeout=0)
        self._buffer = b""
        self.set_hz(1 / 10.0)

    def __stop__(self):
        if self._serial is not None:
            self._serial.flush()
            self._serial.close()
            self._serial = None

    def control(self):
        self.log.debug("Reading Vaisala serial line.")
        for line in self._read_lines():
            self.log.debug(f"Updating: {line!r}")
            try:
                self.update_data(line)
            except ValueError as e:
                self.log.debug(f"Skipping: {e}")
        # in the precipitation on/off autosend mode R3 only comes while it rains
        self._serial.write(f"{self['id_station']}R3\r\n".encode("ascii"))
        return True

    def _read_lines(self):
        while chunk := self._serial.read(4096):
            self._buffer += chunk
        # a message can straddle two reads: keep the unterminated tail for later
        *lines, self._buffer = self._buffer.split(b"\n")
        if len(self._buffer) > 4096:
            self._buffer = b""  # no newline in sight: wrong baud rate or noise
        lines = (line.decode("latin-1").strip() for line in lines)
        return [line for line in lines if line]

    def update_data(self, line):
        station, id_msg, fields = parse_message(line)
        if station != self["id_station"]:
            return
        self._data[id_msg] = {**fields, "obs_time": datetime.now(UTC)}

    def _field(self, id_msg, name, max_age=None):
        message = self._data.get(id_msg)
        if message is None or name not in message:
            return _NO_VALUE
        if max_age is not None and datetime.now(UTC) - message["obs_time"] > max_age:
            return _NO_VALUE
        return message[name]

    def get_last_measurement_time(self):
        # list() first: control() may add a message type while we iterate
        times = [msg["obs_time"] for msg in list(self._data.values())]
        if not times:
            return None
        return max(times).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]

    def temperature(self):
        value, unit = self._field("2", "Ta")
        if unit == "F":
            return (value - 32.0) * 5.0 / 9.0
        return value if unit == "C" else math.nan

    def humidity(self):
        value, unit = self._field("2", "Ua")
        return value if unit == "P" else math.nan

    def pressure(self):
        value, unit = self._field("2", "Pa")
        return value * _PRESSURE_TO_PA.get(unit, math.nan)

    def wind_speed(self):
        value, unit = self._field("1", "Sm")
        return value * _WIND_SPEED_TO_MS.get(unit, math.nan)

    def wind_direction(self):
        value, unit = self._field("1", "Dm")
        return value if unit == "D" else math.nan

    def dew_point(self):
        """
        Dew point in Celsius via the Arden Buck equation
        (https://en.wikipedia.org/wiki/Dew_point).
        """
        b, c, d = 18.678, 257.14, 235.5
        temp, rh = self.temperature(), self.humidity()
        if not rh > 0:
            return math.nan  # log(0) at 0 %RH, and no reading at all
        gamma = math.log(rh / 100.0 * math.exp((b - temp / d) * (temp / (c + temp))))
        return c * gamma / (b - gamma)

    def rain_rate(self):
        value, unit = self._field("3", "Ri", RAIN_MAX_AGE)
        return value * _RAIN_RATE_TO_MM_H.get(unit, math.nan)

    def is_raining(self):
        """
        Rain or hail within the last minute (Ri and Hi are one-minute running
        means). Raises when there is no fresh R3 reading, so that "no data" is
        never read as "dry".
        """
        rate = self.rain_rate()
        if math.isnan(rate):
            raise RuntimeError("no fresh precipitation reading (Ri of an R3 message)")
        hail, _ = self._field("3", "Hi", RAIN_MAX_AGE)
        return rate > 0 or hail > 0
