# -*- coding: utf-8 -*-
"""
Installation and hardware diagnostic (Windows and Raspberry Pi / Linux).

    python -m acquisition_systems.doctor            # full check
    python -m acquisition_systems.doctor --quick    # skip opening hardware / BLE scan

Prints one line per check (OK / WARN / FAIL) with a fix hint for every problem.
Exit status is 1 only when something required to start the application is
missing; absent hardware is a warning because each module can run alone (and
the EMG falls back to the built-in simulator).
"""
import argparse
import asyncio
import importlib
import os
import platform
import sys
import threading
import time
from typing import List, Tuple

OK, WARN, FAIL = "OK", "WARN", "FAIL"
_COLORS = {OK: "\033[32m", WARN: "\033[33m", FAIL: "\033[31m"}


class Reporter:
    def __init__(self) -> None:
        self.results: List[Tuple[str, str, str, str]] = []
        self._color = self._detect_color()

    @staticmethod
    def _detect_color() -> bool:
        if os.environ.get("NO_COLOR"):
            return False
        if os.name == "nt":
            os.system("")
        return sys.stdout.isatty()

    def report(self, status: str, name: str, detail: str = "", hint: str = "") -> None:
        self.results.append((status, name, detail, hint))
        tag = f"{_COLORS[status]}{status:4s}\033[0m" if self._color else f"{status:4s}"
        print(f"  [{tag}] {name}" + (f": {detail}" if detail else ""))
        if hint and status != OK:
            print(f"         -> {hint}")


def section(title: str) -> None:
    print(f"\n{title}")


def check_python(rep: Reporter) -> None:
    v = sys.version_info
    detail = f"{v.major}.{v.minor}.{v.micro} ({sys.executable})"
    if (v.major, v.minor) == (3, 11):
        rep.report(OK, "Python", detail)
    else:
        rep.report(WARN, "Python", detail, "MediaPipe 0.10.x needs Python 3.11: run setup.sh / setup.ps1")


def check_packages(rep: Reporter, gui_backend: str = "qt") -> bool:
    core = [
        ("numpy", "numpy", True),
        ("scipy", "scipy", True),
        ("yaml", "PyYAML", True),
        ("matplotlib", "matplotlib", True),
        ("cv2", "OpenCV (cv2)", True),
        ("mediapipe", "mediapipe", True),
        ("Phidget22", "Phidget22", True),
        ("bleak", "bleak", True),
        ("PyQt5.QtCore", "PyQt5", gui_backend == "qt"),
        ("pyqtgraph", "pyqtgraph", gui_backend == "qt"),
        ("tkinter", "tkinter", gui_backend == "tk"),
    ]
    all_ok = True
    for module, package, required in core:
        try:
            mod = importlib.import_module(module)
            version = getattr(mod, "__version__", getattr(mod, "PYQT_VERSION_STR", ""))
            rep.report(OK, package, str(version))
        except Exception as exc:
            if required:
                all_ok = False
                rep.report(FAIL, package, f"{type(exc).__name__}: {exc}", "re-run the setup script for your platform")
            else:
                rep.report(WARN, package, f"not installed (optional for gui_backend={gui_backend})")
    try:
        import mediapipe as mp
        if not hasattr(mp, "solutions"):
            raise AttributeError("mediapipe.solutions missing")
        rep.report(OK, "MediaPipe Pose API", "mp.solutions.pose available")
    except Exception as exc:
        all_ok = False
        rep.report(FAIL, "MediaPipe Pose API", str(exc), "install mediapipe==0.10.14 (see requirements.txt)")
    return all_ok


def check_config(rep: Reporter):
    try:
        from acquisition_systems.common.config import load_config
        cfg = load_config()
        rep.report(
            OK, "config.yaml",
            f"gui={cfg.gui_backend} emg_source={cfg.emg_source} "
            f"emg={cfg.emg_sample_rate_hz:g} Hz cop={1000 // cfg.cop_interval_ms} Hz",
        )
        return cfg
    except Exception as exc:
        rep.report(FAIL, "config.yaml", str(exc), "fix the value reported above")
        return None


def check_force_plate(rep: Reporter, quick: bool) -> None:
    try:
        from Phidget22.Devices.VoltageRatioInput import VoltageRatioInput
        from Phidget22.Net import Net  # noqa: F401
    except Exception as exc:
        hint = (
            "install the Phidget22 driver (setup.ps1 does it, or phidgets.com/docs/OS_-_Windows)"
            if os.name == "nt" else "run ./setup.sh (installs libphidget22)"
        )
        rep.report(FAIL, "Phidget22 library", str(exc), hint)
        return
    rep.report(OK, "Phidget22 library", "native driver loaded")
    if quick:
        return
    ch = VoltageRatioInput()
    ch.setChannel(0)
    try:
        ch.openWaitForAttachment(3000)
        name = ch.getDeviceName()
        serial = ch.getDeviceSerialNumber()
        rep.report(OK, "PhidgetBridge", f"{name} (serial {serial})")
    except Exception as exc:
        text = str(exc)
        if "access" in text.lower() or "permission" in text.lower():
            hint = "unplug and re-plug the USB cable, then log out/in so the plugdev group applies"
        elif os.name == "nt":
            hint = "connect the 1046_1 by USB; check it appears in the Phidget Control Panel"
        else:
            hint = "connect the 1046_1 by USB (lsusb should list 06c2:003b)"
        rep.report(WARN, "PhidgetBridge", f"not detected ({text.splitlines()[0] if text else 'timeout'})", hint)
    finally:
        try:
            ch.close()
        except Exception:
            pass


def check_camera(rep: Reporter, cfg, quick: bool) -> None:
    from acquisition_systems.workers.camera import open_frame_source, rpicam_binary, rpicam_has_camera
    csi = bool(rpicam_binary()) and rpicam_has_camera()
    if rpicam_binary():
        if csi:
            rep.report(OK, "CSI camera (libcamera)", "detected")
        elif cfg.cam_backend == "rpicam":
            rep.report(WARN, "CSI camera (libcamera)", "none detected but cam_backend is rpicam",
                       "check the ribbon cable and run: rpicam-hello --list-cameras")
        else:
            rep.report(OK, "CSI camera (libcamera)", "none detected; USB camera will be used")
    if quick:
        return
    backend = cfg.cam_backend if cfg.cam_backend != "file" else "auto"
    t0 = time.perf_counter()
    try:
        src = open_frame_source(backend, cfg.cam_index, cfg.cam_width, cfg.cam_height, cfg.cam_fps)
    except Exception as exc:
        rep.report(WARN, "Camera", f"cannot open ({exc})",
                   "change cam_index in config.yaml (0, 1, 2...) or check the USB cable")
        return
    try:
        frames, deadline = 0, time.perf_counter() + 3.0
        shape = None
        while time.perf_counter() < deadline:
            ok, frame = src.read()
            if ok:
                frames += 1
                shape = getattr(frame, "shape", None)
        if frames:
            size = f"{shape[1]}x{shape[0]}" if shape is not None and len(shape) >= 2 else f"{cfg.cam_width}x{cfg.cam_height}"
            rep.report(OK, "Camera", f"{type(src).__name__} {size}, {frames} frames in "
                                     f"{time.perf_counter() - t0:.1f} s")
        else:
            rep.report(WARN, "Camera", "opened but delivered no frames", "close other apps using the camera")
    finally:
        src.close()


def check_emg(rep: Reporter, cfg, quick: bool) -> None:
    if cfg.emg_source == "simulated":
        rep.report(OK, "EMG source", "simulated (no sEMG PCB needed)")
        return
    fallback = " - the built-in simulator will be used" if cfg.emg_source == "auto" else ""
    try:
        from bleak import BleakScanner
    except Exception as exc:
        rep.report(FAIL, "EMG BLE (bleak)", str(exc), "install bleak (pip install bleak)")
        return
    if quick:
        rep.report(OK, "EMG BLE", f"bleak ready (target '{cfg.emg_ble_address or cfg.emg_ble_name}'; scan skipped)")
        return

    async def _scan():
        if cfg.emg_ble_address:
            dev = await BleakScanner.find_device_by_address(cfg.emg_ble_address, timeout=3.0)
            if dev is not None:
                return dev
        return await BleakScanner.find_device_by_name(cfg.emg_ble_name, timeout=3.0)

    # Run bleak in a dedicated MTA thread: OpenCV/DirectShow initializes COM as STA
    # on the main thread on Windows, which blocks WinRT BLE callbacks if shared.
    box: dict = {"dev": None, "err": None}

    def _run_scan():
        try:
            box["dev"] = asyncio.run(_scan())
        except Exception as exc:
            box["err"] = exc

    th = threading.Thread(target=_run_scan, name="doctor-ble-scan", daemon=True)
    th.start()
    th.join(timeout=8.0)
    if th.is_alive():
        box["err"] = TimeoutError("BLE scan thread timed out")

    if box["err"] is not None:
        rep.report(
            WARN, "EMG BLE scan", f"adapter error ({box['err']}){fallback}",
            "enable Bluetooth on this host (on Linux check: systemctl status bluetooth)",
        )
        return
    dev = box["dev"]
    if dev is not None:
        rep.report(OK, "ESP32-C3 sEMG PCB (BLE)", f"found '{dev.name}' ({dev.address})")
    else:
        target = cfg.emg_ble_address or cfg.emg_ble_name
        rep.report(
            WARN, "ESP32-C3 sEMG PCB (BLE)", f"'{target}' not advertising{fallback}",
            "power on the sEMG PCB (battery switch ON); no manual OS pairing or COM port is needed",
        )


def check_display(rep: Reporter) -> None:
    if os.name == "nt" or sys.platform == "darwin":
        rep.report(OK, "Display", "desktop session")
        return
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        rep.report(
            OK, "Display",
            f"DISPLAY={os.environ.get('DISPLAY', '')} WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY', '')}",
        )
    else:
        rep.report(
            WARN, "Display", "no graphical session in this terminal (e.g. SSH)",
            "run on the Pi's desktop, or: export DISPLAY=:0 XAUTHORITY=~/.Xauthority  "
            "(headless: python -m acquisition_systems.session)",
        )


def check_groups(rep: Reporter) -> None:
    if os.name == "nt" or not hasattr(os, "getgroups"):
        return
    import grp
    names = set()
    for gid in os.getgroups():
        try:
            names.add(grp.getgrgid(gid).gr_name)
        except KeyError:
            pass
    expected = ["plugdev", "video"]
    try:
        grp.getgrnam("bluetooth")
        expected.append("bluetooth")
    except KeyError:
        pass
    missing = [g for g in expected if g not in names]
    if missing:
        rep.report(WARN, "User groups", f"missing {', '.join(missing)} in this session",
                   "log out and back in (or reboot) after running setup.sh")
    else:
        rep.report(OK, "User groups", ", ".join(expected))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Check the installation and connected hardware.")
    p.add_argument("--quick", action="store_true", help="do not open the force plate, camera or BLE scanner")
    args = p.parse_args(argv)

    rep = Reporter()
    print(f"Real-Time CoP-JointAngle-EMG diagnostic - {platform.system()} {platform.release()} ({platform.machine()})")
    section("Software")
    check_python(rep)
    cfg = check_config(rep)
    packages_ok = check_packages(rep, gui_backend=cfg.gui_backend if cfg else "qt")
    if cfg is None or not packages_ok:
        print("\nResult: FAIL - fix the items above, then run this diagnostic again.")
        return 1

    section("Hardware")
    check_groups(rep)
    check_force_plate(rep, args.quick)
    check_camera(rep, cfg, args.quick)
    check_emg(rep, cfg, args.quick)
    check_display(rep)

    fails = sum(1 for r in rep.results if r[0] == FAIL)
    warns = sum(1 for r in rep.results if r[0] == WARN)
    if fails:
        print(f"\nResult: FAIL ({fails} error(s), {warns} warning(s))")
        return 1
    if warns:
        print(f"\nResult: READY with {warns} warning(s) - review them above.")
    else:
        print("\nResult: READY - all checks passed.")
    py_cmd = r".\venv\Scripts\python.exe" if os.name == "nt" else "./venv/bin/python"
    print(f"Start the application with:  {py_cmd} -m acquisition_systems.app_gui")
    return 0


if __name__ == "__main__":
    sys.exit(main())
