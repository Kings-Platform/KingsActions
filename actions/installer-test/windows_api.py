"""Thin ctypes layer over the Windows calls the installer test needs; imported only on Windows."""

import ctypes
import json
import os
import subprocess
import sys
import time
import winreg
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_TERMINATE = 0x0001
WM_CLOSE = 0x0010
GWL_STYLE, GWL_EXSTYLE = -16, -20
GW_OWNER = 4
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000

kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindow.restype = wintypes.HWND
user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsHungAppWindow.argtypes = [wintypes.HWND]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [ENUM_PROC, wintypes.LPARAM]
user32.EnumChildWindows.argtypes = [wintypes.HWND, ENUM_PROC, wintypes.LPARAM]


def _text(fn, hwnd) -> str:
    buffer = ctypes.create_unicode_buffer(512)
    fn(hwnd, buffer, len(buffer))
    return buffer.value


def image_path(pid: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        return buffer.value if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)) else ""
    finally:
        kernel32.CloseHandle(handle)


def process_ids() -> list[int]:
    ids = (wintypes.DWORD * 4096)()
    needed = wintypes.DWORD()
    psapi.EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(needed))
    return [ids[i] for i in range(needed.value // ctypes.sizeof(wintypes.DWORD))]


def processes() -> dict[int, str]:
    """pid -> image path, for every process this account can inspect."""
    found = {}
    for pid in process_ids():
        path = image_path(pid)
        if path:
            found[pid] = path
    return found


def terminate(pid: int) -> None:
    handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
    if handle:
        kernel32.TerminateProcess(handle, 1)
        kernel32.CloseHandle(handle)


def child_texts(hwnd) -> list[str]:
    texts = []

    def visit(child, _):
        text = _text(user32.GetWindowTextW, child)
        if text:
            texts.append(text)
        return True

    user32.EnumChildWindows(hwnd, ENUM_PROC(visit), 0)
    return texts


def top_level_windows() -> list[dict]:
    """Every visible top-level window, with what the classification needs."""
    found = []
    paths = processes()

    def visit(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        path = paths.get(pid.value, "")
        found.append(
            {
                "hwnd": int(hwnd or 0),
                "pid": pid.value,
                "process": path,
                "class_name": _text(user32.GetClassNameW, hwnd),
                "title": _text(user32.GetWindowTextW, hwnd),
                "style": user32.GetWindowLongW(hwnd, GWL_STYLE) & 0xFFFFFFFF,
                "ex_style": user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF,
                "owned": bool(user32.GetWindow(hwnd, GW_OWNER)),
                "width": rect.right - rect.left,
                "height": rect.bottom - rect.top,
                "hung": bool(user32.IsHungAppWindow(hwnd)),
                "text": child_texts(hwnd) if path else [],
            }
        )
        return True

    user32.EnumWindows(ENUM_PROC(visit), 0)
    return found


def close_window(hwnd: int) -> None:
    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)


def launch_detached(command: list[str], **kwargs) -> subprocess.Popen:
    """How an app starts its own updater: no console, own process group, out of the job when allowed."""
    base = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(command, creationflags=base | CREATE_BREAKAWAY_FROM_JOB, close_fds=True, **kwargs)
    except OSError:
        return subprocess.Popen(command, creationflags=base, close_fds=True, **kwargs)


def read_uninstall_entries(key_name: str) -> list[dict]:
    """The entries named key_name under the uninstall keys of HKCU and HKLM (both registry views)."""
    path = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{key_name}"
    found = []
    for hive_name, hive in (("HKCU", winreg.HKEY_CURRENT_USER), ("HKLM", winreg.HKEY_LOCAL_MACHINE)):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
                    values = {}
                    index = 0
                    while True:
                        try:
                            name, value, _ = winreg.EnumValue(key, index)
                        except OSError:
                            break
                        values[name] = value
                        index += 1
                    found.append({"hive": hive_name, "values": values})
            except OSError:
                continue
    return found


def hklm_display_names() -> set[str]:
    """DisplayName of every machine-wide uninstall entry (both views)."""
    root = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    names = set()
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root, 0, winreg.KEY_READ | view) as parent:
                index = 0
                while True:
                    try:
                        sub = winreg.EnumKey(parent, index)
                    except OSError:
                        break
                    index += 1
                    try:
                        with winreg.OpenKey(parent, sub) as key:
                            names.add(str(winreg.QueryValueEx(key, "DisplayName")[0]))
                    except OSError:
                        continue
        except OSError:
            continue
    return names


def application_events(since_utc: str) -> str:
    """Application Error / Hang / Windows Error Reporting events since an ISO UTC time, as XML text."""
    query = (
        "*[System[(Provider[@Name='Application Error' or @Name='Application Hang' or @Name='Windows Error Reporting'"
        f" or @Name='.NET Runtime']) and TimeCreated[@SystemTime>='{since_utc}']]]"
    )
    result = subprocess.run(
        ["wevtutil", "qe", "Application", f"/q:{query}", "/f:xml", "/c:100"],
        capture_output=True, text=True, timeout=60, check=False,
    )
    return result.stdout


def screenshot(script: Path, target: Path) -> bool:
    try:
        run = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Path", str(target)],
            capture_output=True, text=True, timeout=60, check=False,
        )
    except subprocess.TimeoutExpired:
        return False
    return run.returncode == 0 and target.is_file()
