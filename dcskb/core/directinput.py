"""Ask Windows which game controllers are attached right now.

DCS names a device "<product name> {<DirectInput instance GUID>}", so enumerating DirectInput
gives exactly the keys used by the binding files. Devices are only listed, never opened.
"""
from __future__ import annotations

import ctypes
import sys
import uuid

DIRECTINPUT_VERSION = 0x0800
DI8DEVCLASS_GAMECTRL = 4
DIEDFL_ATTACHEDONLY = 1
DIENUM_CONTINUE = 1


class _GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    def text(self) -> str:
        return str(uuid.UUID(bytes_le=bytes(self.data))).upper()


class _DeviceInstance(ctypes.Structure):        # DIDEVICEINSTANCEW
    _fields_ = [("size", ctypes.c_uint32), ("instance", _GUID), ("product", _GUID),
                ("dev_type", ctypes.c_uint32), ("instance_name", ctypes.c_wchar * 260),
                ("product_name", ctypes.c_wchar * 260), ("ff_driver", _GUID),
                ("usage_page", ctypes.c_uint16), ("usage", ctypes.c_uint16)]


def attached_controllers() -> list[tuple[str, str]] | None:
    """[(name, instance GUID), ...], or None when Windows could not be asked."""
    if sys.platform != "win32":
        return None
    try:
        interface_id = _GUID.from_buffer_copy(
            uuid.UUID("BF798031-483A-4DA2-AA99-5D64ED369700").bytes_le)   # IID_IDirectInput8W
        module = ctypes.windll.kernel32.GetModuleHandleW
        module.restype = ctypes.c_void_p
        create = ctypes.windll.dinput8.DirectInput8Create
        create.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_GUID),
                           ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
        create.restype = ctypes.c_long
        direct_input = ctypes.c_void_p()
        if create(module(None), DIRECTINPUT_VERSION, ctypes.byref(interface_id),
                  ctypes.byref(direct_input), None) != 0:
            return None

        # IDirectInput8W vtable: 0 QueryInterface, 1 AddRef, 2 Release, 3 CreateDevice,
        # 4 EnumDevices
        vtable = ctypes.cast(direct_input, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.POINTER(_DeviceInstance),
                                           ctypes.c_void_p)
        enumerate_devices = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.c_uint32, callback_type, ctypes.c_void_p,
            ctypes.c_uint32)(vtable[4])
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])

        found: list[tuple[str, str]] = []

        def collect(instance, _reference):
            device = instance.contents
            found.append((device.instance_name, device.instance.text()))
            return DIENUM_CONTINUE

        try:
            result = enumerate_devices(direct_input, DI8DEVCLASS_GAMECTRL, callback_type(collect),
                                       None, DIEDFL_ATTACHEDONLY)
        finally:
            release(direct_input)
        return found if result == 0 else None
    except (OSError, AttributeError, ValueError):
        return None
