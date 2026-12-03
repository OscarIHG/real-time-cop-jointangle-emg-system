# -*- coding: utf-8 -*-
"""
EMGWorker: Wireless sEMG acquisition over BLE 5.0 Nordic UART Service (ESP32-C3)
with optional built-in simulator fallback (no UI, no file I/O).

Transports (expose open/read/write/close; read returns b"" on timeout and
raises ConnectionError when the link is lost):
  * BleTransport              Cross-platform BLE 5.0 NUS via ``bleak``
                              (Windows WinRT, Raspberry Pi/Linux BlueZ, macOS)
  * SimulatedEsp32Transport   Deterministic synthetic 100 Hz sEMG (emg_sim.py)

With ``source="auto"`` the worker tries BLE first and falls back to the
built-in simulator when the sEMG PCB is off or unreachable at connect time
(never mid-session, so real and simulated data are never mixed).
"""

import asyncio
import math
import os
import queue
import re
import threading
import time
from typing import List, Optional

from acquisition_systems.common.types import EmgSample
from acquisition_systems.common.utils import RateMeter, put_counting
from acquisition_systems.workers.emg_sim import SimulatedEsp32Transport


def _dbg(msg: str) -> None:
    if os.environ.get("EMG_DEBUG") == "1":
        print(f"[EMG] {msg}")


_NUMBER = re.compile(rb"^[+-]?\d+(?:\.\d+)?$")
_VBAT = re.compile(rb"^VBAT:([+-]?\d+(?:\.\d+)?)$", re.IGNORECASE)


class LineParser:
    """
    Frames the ESP32-C3 text stream ("0.1234\\r\\n" or "NaN\\r\\n" per sample).

    - Discards the first line after connecting so a partial fragment cannot
      corrupt t=0.
    - Recognizes "NaN" (case-insensitive) as an explicit electrode leads-off
      sample (emits float("nan") and increments ``leads_off_samples`` without
      counting as a parse error or drifting the sample clock).
    - Recognizes optional "VBAT:<volts>" battery telemetry lines.
    - Rejects malformed and out-of-range lines instead of clamping garbage.
    """

    def __init__(self, vmin: float = 0.0, vmax: float = 3.3, tolerance: float = 0.05,
                 drop_first_fragment: bool = True):
        self.vmin = float(vmin)
        self.vmax = float(vmax)
        self.tolerance = float(tolerance)
        self.drop_first_fragment = drop_first_fragment
        self.reset()

    def reset(self) -> None:
        self._tail = b""
        self._synced = not self.drop_first_fragment
        self.parse_errors = 0
        self.out_of_range = 0
        self.leads_off_samples = 0
        self.last_vbat: Optional[float] = None

    def feed(self, chunk: bytes) -> List[float]:
        if not chunk:
            return []
        data = self._tail + chunk
        parts = data.split(b"\n")
        self._tail = parts[-1]
        if len(self._tail) > 64:  # no delimiter in a long run: garbage
            self._tail = b""
            self.parse_errors += 1
        lines = parts[:-1]
        if not self._synced and lines:
            lines = lines[1:]
            self._synced = True
        values: List[float] = []
        for raw in lines:
            text = raw.strip()
            if not text:
                continue
            if text.lower() == b"nan":
                self.leads_off_samples += 1
                values.append(float("nan"))
                continue
            vbat_match = _VBAT.match(text)
            if vbat_match:
                self.last_vbat = float(vbat_match.group(1))
                continue
            if not _NUMBER.match(text):
                self.parse_errors += 1
                continue
            v = float(text)
            if v < self.vmin - self.tolerance or v > self.vmax + self.tolerance:
                self.out_of_range += 1
                continue
            values.append(min(self.vmax, max(self.vmin, v)))
        return values


class BleTransport:
    """
    Cross-platform Bluetooth Low Energy (BLE 5.0 Nordic UART Service) transport
    compatible with Windows 10/11 (WinRT), Linux/Raspberry Pi (BlueZ) and macOS
    (CoreBluetooth) via ``bleak``.
    """

    name = "ble"
    NUS_SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
    NUS_RX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
    NUS_TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

    def __init__(self, target: str = "ESP32Roquiva", address: str = "", connect_timeout: float = 5.0):
        self.target = (target or "ESP32Roquiva").strip()
        self.address = (address or "").strip()
        self.connect_timeout = float(connect_timeout)
        self._rx_queue: "queue.Queue[bytes]" = queue.Queue()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._client = None
        self._connected = threading.Event()
        self._closed = threading.Event()
        self._err: Optional[Exception] = None

    def _on_notify(self, _sender, data: bytearray) -> None:
        if data:
            self._rx_queue.put(bytes(data))

    def _runner(self) -> None:
        from bleak import BleakClient, BleakScanner

        async def _main() -> None:
            try:
                device = None
                if self.address:
                    device = await BleakScanner.find_device_by_address(
                        self.address, timeout=self.connect_timeout
                    )
                if device is None:
                    device = await BleakScanner.find_device_by_name(
                        self.target, timeout=self.connect_timeout
                    )
                if device is None:
                    label = self.address or self.target
                    raise ConnectionError(f"BLE device '{label}' not found")
                async with BleakClient(device, timeout=self.connect_timeout) as client:
                    self._client = client
                    await client.start_notify(self.NUS_TX_UUID, self._on_notify)
                    self._connected.set()
                    while not self._closed.is_set() and client.is_connected:
                        await asyncio.sleep(0.05)
                    try:
                        if client.is_connected:
                            await client.stop_notify(self.NUS_TX_UUID)
                    except Exception:
                        pass
            except Exception as exc:
                self._err = exc
                self._connected.set()
            finally:
                self._client = None
                self._closed.set()

        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(_main())
        finally:
            self._loop = None
            loop.close()

    def open(self) -> None:
        try:
            import bleak  # noqa: F401
        except ImportError as exc:
            raise ConnectionError("bleak not installed (pip install bleak)") from exc
        self._connected.clear()
        self._closed.clear()
        self._err = None
        self._thread = threading.Thread(target=self._runner, name="ble-nus", daemon=True)
        self._thread.start()
        if not self._connected.wait(self.connect_timeout + 3.0):
            self.close()
            raise ConnectionError("BLE connection timed out")
        if self._err is not None:
            err = self._err
            self.close()
            raise ConnectionError(f"BLE connect failed: {err}") from err

    def read(self, max_bytes: int = 4096, timeout: float = 0.2) -> bytes:
        if self._closed.is_set() and self._rx_queue.empty():
            raise ConnectionError("BLE peer disconnected")
        try:
            chunks = [self._rx_queue.get(timeout=timeout)]
        except queue.Empty:
            if self._closed.is_set():
                raise ConnectionError("BLE peer disconnected")
            return b""
        total = len(chunks[0])
        while not self._rx_queue.empty() and total < max_bytes:
            try:
                nxt = self._rx_queue.get_nowait()
            except queue.Empty:
                break
            chunks.append(nxt)
            total += len(nxt)
        return b"".join(chunks)

    def write(self, data: bytes) -> None:
        client, loop = self._client, self._loop
        if client is None or loop is None or self._closed.is_set() or loop.is_closed():
            return
        fut = asyncio.run_coroutine_threadsafe(
            client.write_gatt_char(self.NUS_RX_UUID, data, response=False), loop
        )
        try:
            fut.result(timeout=1.5)
        except Exception as exc:
            _dbg(f"BLE write failed: {exc}")

    def close(self) -> None:
        self._closed.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None


class EMGWorker:
    """
    Start/stop lifecycle:
        w = EMGWorker(ble_name="ESP32Roquiva", sample_rate_hz=100, source="auto")
        w.start(); w.wait_ready(8.0); ... drain w.queue ... ; w.stop()
    """

    def __init__(
        self,
        ble_name: str = "ESP32Roquiva",
        ble_address: str = "",
        clamp_min: float = 0.0,
        clamp_max: float = 3.3,
        start_token: str = "1",
        stop_token: str = "2",
        sample_rate_hz: float = 100.0,
        queue_size: int = 10000,
        source: str = "auto",
        connect_timeout_s: float = 5.0,
        transport=None,
    ):
        if sample_rate_hz <= 0:
            raise ValueError("sample_rate_hz must be greater than zero")
        if source not in ("auto", "ble", "simulated"):
            raise ValueError("source must be auto, ble or simulated")
        self.ble_name = ble_name
        self.ble_address = ble_address
        self.vmin = float(clamp_min)
        self.vmax = float(clamp_max)
        self.start_token = start_token
        self.stop_token = stop_token
        self.sample_rate_hz = float(sample_rate_hz)
        self.sample_interval = 1.0 / float(sample_rate_hz)
        self.requested_source = source
        self.connect_timeout_s = float(connect_timeout_s)
        self._transport_override = transport

        self.queue: queue.Queue = queue.Queue(maxsize=max(1, int(queue_size)))
        self.dropped_samples = 0
        self.source: Optional[str] = None
        self.error: Optional[str] = None
        self.leads_off: bool = False
        self.connected = threading.Event()
        self.finished = threading.Event()
        self.rate = RateMeter()
        self.parser = LineParser(self.vmin, self.vmax)
        self._transport = None
        self._io_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._sample_clock: Optional[float] = None

    @property
    def parse_errors(self) -> int:
        return self.parser.parse_errors + self.parser.out_of_range

    @property
    def leads_off_samples(self) -> int:
        return self.parser.leads_off_samples

    @property
    def battery_v(self) -> Optional[float]:
        return self.parser.last_vbat

    # ---------- connection ----------
    def _ble_transport(self) -> BleTransport:
        return BleTransport(
            target=self.ble_name,
            address=self.ble_address,
            connect_timeout=self.connect_timeout_s,
        )

    def _simulated_transport(self) -> SimulatedEsp32Transport:
        return SimulatedEsp32Transport(self.sample_rate_hz, self.start_token, self.stop_token)

    def _open_transport(self):
        if self._transport_override is not None:
            transport = self._transport_override
            transport.open()
            return transport
        if self.requested_source == "simulated":
            transport = self._simulated_transport()
            transport.open()
            return transport
        transport = self._ble_transport()
        try:
            transport.open()
            return transport
        except Exception as exc:
            if self.requested_source != "auto":
                raise
            print(f"[EMG] WARNING: ESP32-C3 BLE not reachable ({exc}). Falling back to the simulated sEMG source.")
            transport = self._simulated_transport()
            transport.open()
            return transport

    # ---------- main loop ----------
    def _loop(self) -> None:
        try:
            transport = self._open_transport()
        except Exception as exc:
            self.error = f"connect failed: {exc}"
            print(f"[EMG] {self.error}")
            self.finished.set()
            return
        with self._io_lock:
            self._transport = transport
            if self._stop.is_set():
                self._close_transport()
                self.finished.set()
                return
            self.source = getattr(transport, "name", "ble")
            self.parser = LineParser(self.vmin, self.vmax)
            self.leads_off = False
            if self.start_token:
                transport.write(self.start_token.encode("utf-8"))
        self.connected.set()
        _dbg(f"Streaming from {self.source}")

        try:
            while not self._stop.is_set():
                vals = self.parser.feed(transport.read(4096, timeout=0.2))
                if not vals:
                    continue
                batch_end = time.perf_counter()
                if self._sample_clock is None:
                    self._sample_clock = batch_end - (len(vals) - 1) * self.sample_interval
                elif batch_end - self._sample_clock > max(1.0, len(vals) * self.sample_interval * 10):
                    self._sample_clock = batch_end - (len(vals) - 1) * self.sample_interval

                for v in vals:
                    t = self._sample_clock
                    self._sample_clock += self.sample_interval
                    self.leads_off = math.isnan(v)
                    if not put_counting(self.queue, EmgSample(t=t, value=v)):
                        self.dropped_samples += 1
                self.rate.tick(len(vals), batch_end)
        except ConnectionError as exc:
            if not self._stop.is_set():
                self.error = str(exc)
                print(f"[EMG] link lost: {exc}")
        finally:
            with self._io_lock:
                self._close_transport()
            self._sample_clock = None
            self.finished.set()

    def _close_transport(self) -> None:
        """Send the stop token first, then close (caller holds _io_lock)."""
        transport, self._transport = self._transport, None
        if transport is None:
            return
        if self.stop_token:
            try:
                transport.write(self.stop_token.encode("utf-8"))
                time.sleep(0.05)
            except Exception as exc:
                _dbg(f"Stop token send failed (ignored): {exc}")
        try:
            transport.close()
        except Exception as exc:
            _dbg(f"Close failed (ignored): {exc}")

    # ---------- public API ----------
    def start(self) -> None:
        """Start background reader which connects asynchronously."""
        if self._thread and self._thread.is_alive():
            return
        while True:
            try:
                self.queue.get_nowait()
            except queue.Empty:
                break
        self._stop.clear()
        self.connected.clear()
        self.finished.clear()
        self.dropped_samples = 0
        self.leads_off = False
        self.error = None
        self._thread = threading.Thread(target=self._loop, name="emg-reader", daemon=True)
        self._thread.start()
        _dbg("Reader thread started.")

    def wait_ready(self, timeout: float) -> bool:
        """Block until streaming started (True) or the connection failed/timed out (False)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.connected.is_set():
                return True
            if self.finished.is_set():
                return False
            time.sleep(0.02)
        return self.connected.is_set()

    def stop(self) -> None:
        self._stop.set()
        with self._io_lock:
            self._close_transport()
        if self._thread:
            self._thread.join(timeout=2.5)
            self._thread = None
        _dbg("Stopped.")
