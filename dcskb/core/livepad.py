"""Read what is being pressed on the controllers, numbered the way DCS numbers it.

Controllers are opened through DirectInput in non-exclusive background mode and only read.
``PressDetector`` turns successive states into DCS key names and has no Windows dependency.
"""
from __future__ import annotations

import ctypes
import sys
import uuid
from dataclasses import dataclass

from .directinput import (DI8DEVCLASS_GAMECTRL, DIEDFL_ATTACHEDONLY, DIENUM_CONTINUE,
                          DIRECTINPUT_VERSION, _DeviceInstance, _GUID)

AXIS_KEYS = ("JOY_X", "JOY_Y", "JOY_Z", "JOY_RX", "JOY_RY", "JOY_RZ", "JOY_SLIDER1",
             "JOY_SLIDER2")
POV_WAYS = ("U", "UR", "R", "DR", "D", "DL", "L", "UL")
BUTTONS = 128
AXIS_THRESHOLD = 20000          # of the 0..65535 range: a deliberate movement, not drift
SETTLE = 0.45                   # seconds to wait for a better candidate than a release/axis


@dataclass(frozen=True)
class State:
    buttons: frozenset          # pressed button numbers, 1-based
    povs: tuple                 # per hat: "" or a direction from POV_WAYS
    axes: tuple                 # raw values in AXIS_KEYS order

    def keys(self) -> set[str]:
        """Everything held right now, as DCS key names."""
        held = {f"JOY_BTN{n}" for n in self.buttons}
        held.update(f"JOY_BTN_POV{i}_{way}" for i, way in enumerate(self.povs, 1) if way)
        return held


class PressDetector:
    """Wait for the next deliberate input.

    A new press or hat movement wins at once. Switching a toggle off only produces a release,
    and a knob only moves an axis, so those are reported if nothing better follows shortly.
    """

    def __init__(self, axes: bool = True):
        self.axes = axes
        self.reset()

    def reset(self) -> None:
        self._baseline: dict = {}
        self._previous: dict = {}
        self._pending: tuple | None = None          # (rank, deadline, device, key)

    def feed(self, now: float, states: dict) -> tuple[str, str] | None:
        """``states`` is {device id: State}. Returns (device id, DCS key) once known."""
        for device, state in states.items():
            if device not in self._previous:
                self._baseline[device] = self._previous[device] = state
                continue
            before = self._previous[device]
            self._previous[device] = state
            pressed = state.buttons - before.buttons
            if pressed:
                return self._found(device, f"JOY_BTN{min(pressed)}")
            for index, way in enumerate(state.povs):
                old = before.povs[index] if index < len(before.povs) else ""
                if way and way != old:
                    return self._found(device, f"JOY_BTN_POV{index + 1}_{way}")
            released = before.buttons - state.buttons
            if released & self._baseline[device].buttons:
                # Only switches that were already on count: others are the tail of a press.
                key = f"JOY_BTN{min(released & self._baseline[device].buttons)}"
                self._offer(1, now, device, key)
            elif self.axes:
                start = self._baseline[device].axes
                moved = [(abs(v - start[i]), i) for i, v in enumerate(state.axes)
                         if i < len(start) and abs(v - start[i]) > AXIS_THRESHOLD]
                if moved:
                    self._offer(2, now, device, AXIS_KEYS[max(moved)[1]])
        if self._pending and now >= self._pending[1]:
            return self._found(self._pending[2], self._pending[3])
        return None

    def _offer(self, rank: int, now: float, device: str, key: str) -> None:
        if self._pending is None or rank < self._pending[0]:
            self._pending = (rank, now + SETTLE, device, key)

    def _found(self, device: str, key: str) -> tuple[str, str]:
        self.reset()
        return device, key


# --- DirectInput ---------------------------------------------------------------
class _ObjectFormat(ctypes.Structure):          # DIOBJECTDATAFORMAT
    _fields_ = [("guid", ctypes.POINTER(_GUID)), ("offset", ctypes.c_uint32),
                ("type", ctypes.c_uint32), ("flags", ctypes.c_uint32)]


class _DataFormat(ctypes.Structure):            # DIDATAFORMAT
    _fields_ = [("size", ctypes.c_uint32), ("object_size", ctypes.c_uint32),
                ("flags", ctypes.c_uint32), ("data_size", ctypes.c_uint32),
                ("count", ctypes.c_uint32), ("objects", ctypes.POINTER(_ObjectFormat))]


class _Data(ctypes.Structure):
    _fields_ = [("axes", ctypes.c_int32 * 8), ("povs", ctypes.c_uint32 * 4),
                ("buttons", ctypes.c_ubyte * BUTTONS)]


class _Capabilities(ctypes.Structure):          # DIDEVCAPS
    _fields_ = [(name, ctypes.c_uint32) for name in
                ("size", "flags", "dev_type", "axes", "buttons", "povs", "sample", "resolution",
                 "firmware", "hardware", "driver")]


def _guid(text: str) -> _GUID:
    return _GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


def _data_format():
    """The layout of ``_Data``: 8 axes, 4 hats, 128 buttons, all optional."""
    axis = "A36D02{}-C9F3-11CF-BFC7-444553540000"
    guids = [_guid(axis.format(code)) for code in ("E0", "E1", "E2", "F4", "F5", "E3", "E4",
                                                   "E4", "F2")]
    optional_any = 0x80000000 | 0x00FFFF00
    objects = [_ObjectFormat(ctypes.pointer(guids[i]), i * 4, 0x03 | optional_any, 0)
               for i in range(8)]
    objects += [_ObjectFormat(ctypes.pointer(guids[8]), 32 + i * 4, 0x10 | optional_any, 0)
                for i in range(4)]
    objects += [_ObjectFormat(None, 48 + i, 0x0C | optional_any, 0) for i in range(BUTTONS)]
    array = (_ObjectFormat * len(objects))(*objects)
    layout = _DataFormat(ctypes.sizeof(_DataFormat), ctypes.sizeof(_ObjectFormat), 1,
                         ctypes.sizeof(_Data), len(objects), array)
    return layout, array, guids                  # keep referenced while in use


def _method(interface: ctypes.c_void_p, index: int, *argument_types, result=ctypes.c_long):
    table = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    function = ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *argument_types)(table[index])
    return lambda *arguments: function(interface, *arguments)


def _pov_way(value: int) -> str:
    if value & 0xFFFF == 0xFFFF:
        return ""
    return POV_WAYS[((value + 2250) // 4500) % 8]


class _Range(ctypes.Structure):                 # DIPROPRANGE
    _fields_ = [(name, ctypes.c_uint32) for name in ("size", "header_size", "object", "how")]         + [("low", ctypes.c_int32), ("high", ctypes.c_int32)]


def _has_axis(device: ctypes.c_void_p, offset: int) -> bool:
    """Whether the object at this place in the data format exists: only then has it a range."""
    value = _Range(size=ctypes.sizeof(_Range), header_size=16, object=offset, how=1)  # BYOFFSET
    return _method(device, 5, ctypes.c_void_p, ctypes.POINTER(_Range))(
        ctypes.c_void_p(4), ctypes.byref(value)) == 0                  # DIPROP_RANGE


class ControllerReader:
    """All attached game controllers, ready to be polled. Close when done."""

    def __init__(self, window_handle: int):
        self.names: dict[str, str] = {}          # instance GUID -> product name
        self._devices: dict[str, tuple] = {}     # GUID -> (interface, hat count)
        self.axes: dict[str, set[str]] = {}      # GUID -> axis keys the hardware really has
        self._input = ctypes.c_void_p()
        self.error = ""
        if sys.platform != "win32":
            self.error = "reading controllers is only possible on Windows"
            return
        try:
            self._open(window_handle)
        except (OSError, AttributeError, ValueError) as exc:
            self.error = f"controllers could not be opened: {exc}"

    def _open(self, window_handle: int) -> None:
        module = ctypes.windll.kernel32.GetModuleHandleW
        module.restype = ctypes.c_void_p
        create = ctypes.windll.dinput8.DirectInput8Create
        create.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_GUID),
                           ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
        create.restype = ctypes.c_long
        interface_id = _guid("BF798031-483A-4DA2-AA99-5D64ED369700")
        if create(module(None), DIRECTINPUT_VERSION, ctypes.byref(interface_id),
                  ctypes.byref(self._input), None) != 0:
            self.error = "DirectInput is not available"
            return

        found: list[tuple[str, bytes]] = []
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.POINTER(_DeviceInstance),
                                           ctypes.c_void_p)

        def collect(instance, _reference):
            device = instance.contents
            found.append((device.instance_name, bytes(device.instance.data)))
            return DIENUM_CONTINUE

        callback = callback_type(collect)
        _method(self._input, 4, ctypes.c_uint32, callback_type, ctypes.c_void_p,
                ctypes.c_uint32)(DI8DEVCLASS_GAMECTRL, callback, None, DIEDFL_ATTACHEDONLY)

        layout, array, guids = _data_format()
        self._keep = (layout, array, guids)
        for name, raw in found:
            instance = _GUID.from_buffer_copy(raw)
            device = ctypes.c_void_p()
            if _method(self._input, 3, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p),
                       ctypes.c_void_p)(ctypes.byref(instance), ctypes.byref(device), None) != 0:
                continue
            ready = _method(device, 11, ctypes.POINTER(_DataFormat))(ctypes.byref(layout)) == 0
            # DISCL_BACKGROUND | DISCL_NONEXCLUSIVE: others keep full use of the device.
            ready = ready and _method(device, 13, ctypes.c_void_p, ctypes.c_uint32)(
                window_handle, 0x08 | 0x02) == 0
            capabilities = _Capabilities(size=ctypes.sizeof(_Capabilities))
            ready = ready and _method(device, 3, ctypes.POINTER(_Capabilities))(
                ctypes.byref(capabilities)) == 0
            if not ready:
                _method(device, 2, result=ctypes.c_ulong)()
                continue
            _method(device, 7)()                 # Acquire
            key = instance.text()
            self.names[key] = name
            self._devices[key] = (device, min(capabilities.povs, 4))
            self.axes[key] = {name for index, name in enumerate(AXIS_KEYS)
                              if _has_axis(device, index * 4)}

    def read(self) -> dict[str, State]:
        states = {}
        for key, (device, hats) in self._devices.items():
            _method(device, 25)()                # Poll
            data = _Data()
            get = _method(device, 9, ctypes.c_uint32, ctypes.c_void_p)
            if get(ctypes.sizeof(data), ctypes.byref(data)) != 0:
                _method(device, 7)()             # lost: acquire again, read next time
                _method(device, 25)()
                if get(ctypes.sizeof(data), ctypes.byref(data)) != 0:
                    continue
            states[key] = State(
                frozenset(i + 1 for i, value in enumerate(data.buttons) if value & 0x80),
                tuple(_pov_way(data.povs[i]) for i in range(hats)),
                tuple(data.axes))
        return states

    def close(self) -> None:
        for device, _ in self._devices.values():
            _method(device, 8)()                 # Unacquire
            _method(device, 2, result=ctypes.c_ulong)()
        self._devices = {}
        if self._input:
            _method(self._input, 2, result=ctypes.c_ulong)()
            self._input = ctypes.c_void_p()
