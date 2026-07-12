# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Parser-level tests for the Vaisala driver (no hardware required)."""

from pathlib import Path

from chimera_vaisala.instruments.vaisala import Vaisala

EXAMPLE_DATA = Path(__file__).parent / "example_data.txt"


def _feed_example_lines():
    station = Vaisala()
    for line in EXAMPLE_DATA.read_text().splitlines():
        try:
            station.update_data(line)
        except IndexError:
            # Lines without a parseable header (e.g. the start-up banner).
            pass
    return station


def test_parses_temperature_humidity_pressure():
    station = _feed_example_lines()
    # Sample "2" messages report ~20 C, ~50 %RH, ~1010 hPa.
    assert 15.0 < station.temperature() < 25.0
    assert 40.0 < station.humidity() < 60.0
    # hPa suffix "H" must be converted to Pascal.
    assert 100000.0 < station.pressure() < 102000.0


def test_parses_wind():
    station = _feed_example_lines()
    assert 0.0 <= station.wind_direction() <= 360.0
    # m/s suffix "M" is the canonical unit, so no scaling.
    assert 0.0 <= station.wind_speed() < 5.0


def test_dew_point_below_temperature():
    station = _feed_example_lines()
    assert station.dew_point() < station.temperature()
