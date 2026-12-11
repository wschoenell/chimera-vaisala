# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vaisala on a real Manager, reading a transmitter simulated on a pty."""

import math
import os
import pty
import random
import select
import sys
import threading
import time
import tty
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from chimera.core.bus import Bus
from chimera.core.manager import Manager
from chimera.core.site import Site

from chimera_vaisala.instruments import vaisala
from chimera_vaisala.instruments.vaisala import Vaisala

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs a pty")

EXAMPLE_DATA = Path(__file__).parent / "example_data.txt"
PTU = b"0R2,Ta=21.4C,Ua=55.0P,Pa=1010.0H\r\n"
DRY = b"0R3,Rc=0.00M,Rd=0s,Ri=0.0M,Hc=0.0M,Hd=0s,Hi=0.0M\r\n"
RAIN = b"0R3,Rc=0.20M,Rd=40s,Ri=2.7M,Hc=0.0M,Hd=0s,Hi=0.0M\r\n"


class Transmitter:
    """The far end of a pty: sends what a test writes and answers R3 polls."""

    def __init__(self):
        self._master, self._slave = pty.openpty()
        tty.setraw(self._slave)
        self.device = os.ttyname(self._slave)
        self.r3_reply = None  # answer to a "0R3" poll; None stays silent
        self.polls = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def send(self, data):
        os.write(self._master, data)

    def _serve(self):
        received = b""
        while not self._stop.is_set():
            if not select.select([self._master], [], [], 0.05)[0]:
                continue
            try:
                received += os.read(self._master, 1024)
            except OSError:
                return
            *commands, received = received.split(b"\r\n")
            for command in commands:
                if command == b"0R3":
                    self.polls += 1
                    if self.r3_reply is not None:
                        os.write(self._master, self.r3_reply)

    def close(self):
        self._stop.set()
        self._thread.join(timeout=5)
        os.close(self._slave)
        os.close(self._master)


class FastVaisala(Vaisala):
    def __start__(self):
        super().__start__()
        self.set_hz(20)  # many control() cycles per test instead of one per 10 s


@pytest.fixture
def transmitter():
    transmitter = Transmitter()
    yield transmitter
    transmitter.close()


@pytest.fixture
def manager():
    bus = Bus(f"tcp://127.0.0.1:{random.randint(20000, 60000)}")
    bus_thread = threading.Thread(target=bus.run_forever, daemon=True)
    bus_thread.start()
    assert bus._bus_started.wait(5)
    manager = Manager(bus, site=Site())
    yield manager
    manager.shutdown()
    bus.shutdown()
    bus_thread.join(timeout=10)


@pytest.fixture
def station(transmitter, manager):
    return manager.add_class(FastVaisala, "wx", {"device": transmitter.device})


def wait_until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return True
        except Exception:
            pass
        time.sleep(0.05)
    return False


def settle():
    time.sleep(0.3)  # several 20 Hz cycles, so each write is read on its own


def test_example_data_in_canonical_units(station, transmitter):
    # the transmitter ends lines with CRLF; the file has the start-up banner
    transmitter.send(EXAMPLE_DATA.read_bytes().replace(b"\n", b"\r\n"))
    assert wait_until(lambda: station.wind_direction() == 19.0)
    assert station.temperature() == 20.0
    assert station.humidity() == 49.7
    assert station.pressure() == pytest.approx(101020.0)  # hPa
    assert station.wind_speed() == pytest.approx(0.1)  # m/s
    assert 9.0 < station.dew_point() < station.temperature()

    last = datetime.strptime(
        station.get_last_measurement_time(), "%Y-%m-%dT%H:%M:%S.%f"
    )
    assert abs(last.replace(tzinfo=UTC) - datetime.now(UTC)) < timedelta(seconds=10)

    cards = {card[0]: card[1] for card in station.get_metadata(None)}
    assert cards["ENVTEM"] == 20.0
    assert cards["ENVHUM"] == 49.7
    assert cards["ENVPRE"] == 101020.0
    assert cards["ENVDIR"] == 19.0


def test_no_data_reads_nan(station):
    for read in (
        station.temperature,
        station.dew_point,
        station.humidity,
        station.pressure,
        station.wind_speed,
        station.wind_direction,
        station.rain_rate,
    ):
        assert math.isnan(read())
    assert station.get_last_measurement_time() is None
    cards = {card[0]: card[1] for card in station.get_metadata(None)}
    assert math.isnan(cards["ENVTEM"])


def test_message_split_across_reads(station, transmitter):
    transmitter.send(b"0R2,Ta=21")
    settle()
    assert math.isnan(station.temperature())
    transmitter.send(b".4C,Ua=55.0P,Pa=10")
    settle()
    assert math.isnan(station.pressure())
    transmitter.send(b"10.0H\r\n")
    assert wait_until(lambda: station.pressure() == 101000.0)
    assert station.temperature() == 21.4
    assert station.humidity() == 55.0


def test_bad_line_does_not_drop_the_rest(station, transmitter):
    transmitter.send(b"line noise\r\n" + PTU)
    assert wait_until(lambda: station.temperature() == 21.4)


def test_other_station_is_ignored(station, transmitter):
    transmitter.send(PTU + b"1R2,Ta=30.0C,Ua=10.0P,Pa=900.0H\r\n")
    assert wait_until(lambda: station.temperature() == 21.4)
    settle()
    assert station.temperature() == 21.4


def test_invalid_values_read_nan(station, transmitter):
    # the manual's "#" unit marks a value the transmitter could not measure
    transmitter.send(
        b"0R2,Ta=21.4#,Ua=55.0P,Pa=1010.0#\r\n0R1,Dm=019#,Sm=0.3#\r\n" + RAIN
    )
    assert wait_until(lambda: station.humidity() == 55.0)
    assert wait_until(lambda: station.get_last_measurement_time() is not None)
    settle()
    for read in (
        station.temperature,
        station.dew_point,
        station.pressure,
        station.wind_speed,
        station.wind_direction,
    ):
        assert math.isnan(read())


def test_dew_point_at_zero_humidity(station, transmitter):
    transmitter.send(b"0R2,Ta=21.4C,Ua=0.0P,Pa=1010.0H\r\n")
    assert wait_until(lambda: station.temperature() == 21.4)
    assert math.isnan(station.dew_point())


def test_rain_on_and_off(station, transmitter):
    transmitter.r3_reply = DRY
    assert wait_until(lambda: station.is_raining() is False)
    assert station.rain_rate() == 0.0

    transmitter.r3_reply = RAIN
    assert wait_until(lambda: station.is_raining() is True)
    assert station.rain_rate() == 2.7  # mm/h

    transmitter.r3_reply = DRY
    assert wait_until(lambda: station.is_raining() is False)
    assert station.rain_rate() == 0.0


def test_rain_in_inches_and_hail(station, transmitter):
    transmitter.r3_reply = b"0R3,Rc=0.01I,Rd=10s,Ri=0.10I,Hc=0H,Hd=0s,Hi=0H\r\n"
    assert wait_until(lambda: station.rain_rate() == pytest.approx(2.54))
    assert station.is_raining() is True

    transmitter.r3_reply = b"0R3,Rc=0.00M,Rd=0s,Ri=0.0M,Hc=0.3M,Hd=10s,Hi=12.0M\r\n"
    assert wait_until(lambda: station.rain_rate() == 0.0)
    assert station.is_raining() is True


def test_no_precipitation_reading_raises(station, transmitter):
    # the precipitation on/off autosend mode is silent while dry: the driver
    # must ask, and must not answer "dry" when nobody answered it
    transmitter.send(PTU)
    assert wait_until(lambda: station.temperature() == 21.4)
    assert wait_until(lambda: transmitter.polls >= 3)
    assert math.isnan(station.rain_rate())
    with pytest.raises(Exception, match="no fresh precipitation reading"):
        station.is_raining()

    transmitter.r3_reply = b"0R3,Rc=0.00M,Rd=0s,Ri=0.0#,Hc=0.0M,Hd=0s,Hi=0.0M\r\n"
    assert wait_until(lambda: transmitter.polls >= 6)
    with pytest.raises(Exception, match="no fresh precipitation reading"):
        station.is_raining()


def test_precipitation_reading_goes_stale(station, transmitter, monkeypatch):
    monkeypatch.setattr(vaisala, "RAIN_MAX_AGE", timedelta(seconds=0.5))
    transmitter.r3_reply = DRY
    assert wait_until(lambda: station.is_raining() is False)

    transmitter.r3_reply = None
    transmitter.send(PTU)  # the station itself stays fresh
    time.sleep(1.0)
    assert station.temperature() == 21.4
    with pytest.raises(Exception, match="no fresh precipitation reading"):
        station.is_raining()
