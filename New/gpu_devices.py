"""Windows DXGI adapter discovery for Heshbil's optional ONNX DirectML path.

DirectML's device_id is the IDXGIFactory::EnumAdapters index, not the Windows
Task Manager GPU number in a way the application should guess. This module
queries DXGI directly, ranks discrete adapters first, and never depends on a
vendor-specific CUDA package.

On non-Windows systems or when DXGI enumeration fails, callers receive an
empty list and may use DirectML's default adapter as a last-resort candidate.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes


# DXGI_ADAPTER_FLAG_SOFTWARE
_REMOTE_ADAPTER_FLAG = 0x1
_SOFTWARE_ADAPTER_FLAG = 0x2
_MIB = 1024 * 1024


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_uint32), ("HighPart", ctypes.c_int32)]


class _DXGI_ADAPTER_DESC1(ctypes.Structure):
    _fields_ = [
        ("Description", ctypes.c_wchar * 128),
        ("VendorId", ctypes.c_uint32),
        ("DeviceId", ctypes.c_uint32),
        ("SubSysId", ctypes.c_uint32),
        ("Revision", ctypes.c_uint32),
        ("DedicatedVideoMemory", ctypes.c_size_t),
        ("DedicatedSystemMemory", ctypes.c_size_t),
        ("SharedSystemMemory", ctypes.c_size_t),
        ("AdapterLuid", _LUID),
        ("Flags", ctypes.c_uint32),
    ]


def _com_method(pointer, slot, restype, argtypes):
    """Return a callable for a COM vtable slot (Windows only)."""
    vtable = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    address = vtable[slot]
    prototype = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return prototype(address)


def _release_com(pointer):
    if pointer:
        try:
            release = _com_method(pointer, 2, ctypes.c_uint32, [])
            release(pointer)
        except Exception:
            pass


def enumerate_dxgi_adapters():
    """Return hardware adapters in exact DXGI enumeration order.

    Each item contains the DirectML adapter index, display name, PCI vendor /
    device IDs, and dedicated/shared memory. Returns [] when DXGI is unavailable.
    The function is intentionally dependency-free and safe to call on any OS.
    """
    if sys.platform != "win32":
        return []

    factory = ctypes.c_void_p()
    adapters = []
    # IID_IDXGIFactory1
    iid = _GUID(0x770AAE78, 0xF26F, 0x4DBA,
                (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))

    try:
        dxgi = ctypes.WinDLL("dxgi", use_last_error=True)
        create_factory = dxgi.CreateDXGIFactory1
        create_factory.argtypes = [ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
        create_factory.restype = ctypes.c_int32
        hr = create_factory(ctypes.byref(iid), ctypes.byref(factory))
        if hr < 0 or not factory.value:
            return []

        # IDXGIFactory1::EnumAdapters1 is vtable slot 12.
        enum_adapters = _com_method(
            factory, 12, ctypes.c_int32,
            [ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)])

        for index in range(32):
            adapter = ctypes.c_void_p()
            hr = enum_adapters(factory, index, ctypes.byref(adapter))
            if hr < 0 or not adapter.value:
                break
            try:
                desc = _DXGI_ADAPTER_DESC1()
                # IDXGIAdapter1::GetDesc1 is vtable slot 10.
                get_desc = _com_method(adapter, 10, ctypes.c_int32,
                                       [ctypes.POINTER(_DXGI_ADAPTER_DESC1)])
                desc_hr = get_desc(adapter, ctypes.byref(desc))
                if desc_hr < 0:
                    continue
                if desc.Flags & (_REMOTE_ADAPTER_FLAG | _SOFTWARE_ADAPTER_FLAG):
                    continue
                name = str(desc.Description).strip()
                adapters.append({
                    "index": int(index),
                    "name": name or f"DXGI adapter {index}",
                    "vendor_id": int(desc.VendorId),
                    "device_id": int(desc.DeviceId),
                    "dedicated_memory_bytes": int(desc.DedicatedVideoMemory),
                    "dedicated_memory_mb": round(int(desc.DedicatedVideoMemory) / _MIB),
                    "shared_memory_bytes": int(desc.SharedSystemMemory),
                    "software": False,
                })
            finally:
                _release_com(adapter)
    except Exception:
        # DXGI probing must never prevent the CPU-only reader from starting.
        return []
    finally:
        _release_com(factory)

    return adapters


def prioritize_directml_adapters(adapters):
    """Prefer a dedicated/discrete GPU, then try all remaining hardware GPUs.

    This deliberately prioritizes dedicated memory over vendor branding alone:
    it also works on AMD/Intel Arc systems and future hybrid laptops. Original
    DXGI indices are preserved; only the attempt order changes.
    """
    usable = [a for a in (adapters or []) if not a.get("software", False)]

    def rank(adapter):
        dedicated = int(adapter.get("dedicated_memory_bytes", 0) or 0)
        vendor = int(adapter.get("vendor_id", 0) or 0)
        # A discrete-class adapter normally has meaningful dedicated VRAM.
        # Dedicated memory is the primary signal; vendor IDs are a tie-breaker.
        discrete = dedicated >= 256 * _MIB
        known_discrete_vendor = vendor in (0x10DE, 0x1002)  # NVIDIA / AMD
        return (1 if discrete else 0,
                1 if (discrete and known_discrete_vendor) else 0,
                dedicated,
                -int(adapter.get("index", 0)))

    return sorted(usable, key=rank, reverse=True)


def directml_adapter_candidates():
    """Return adapters in recommended attempt order, with a safe DXGI-0 fallback."""
    adapters = enumerate_dxgi_adapters()
    ranked = prioritize_directml_adapters(adapters)
    if ranked:
        return ranked
    return [{
        "index": 0,
        "name": "Windows default DirectML adapter (DXGI enumeration unavailable)",
        "vendor_id": 0,
        "device_id": 0,
        "dedicated_memory_bytes": 0,
        "dedicated_memory_mb": 0,
        "shared_memory_bytes": 0,
        "software": False,
        "fallback": True,
    }]


def describe_adapter(adapter):
    """Compact human-readable adapter description for logs and diagnostics."""
    vendor = int(adapter.get("vendor_id", 0) or 0)
    vendor_name = {0x10DE: "NVIDIA", 0x1002: "AMD", 0x8086: "Intel"}.get(vendor)
    prefix = f"{vendor_name} " if vendor_name and not str(adapter.get("name", "")).lower().startswith(vendor_name.lower()) else ""
    memory = int(adapter.get("dedicated_memory_mb", 0) or 0)
    memory_text = f", {memory} MB dedicated" if memory else ""
    return f"DXGI #{int(adapter.get('index', 0))}: {prefix}{adapter.get('name', 'Unknown GPU')}{memory_text}"
