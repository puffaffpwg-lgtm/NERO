"""Small fixed Windows adapter. No shell, document paths, URLs or arguments."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess

APPS = {
    "notepad": ("notepad.exe", "Microsoft.WindowsNotepad_", {"notepad.exe"}),
    "calculator": ("calc.exe", "Microsoft.WindowsCalculator_", {"calc.exe", "calculatorapp.exe"}),
    "paint": ("mspaint.exe", "Microsoft.Paint_", {"mspaint.exe"}),
}


class WindowsActions:
    def execute(self, action):
        if os.name != "nt":
            return "unsupported_platform"
        if action.action == "audio.volume":
            return self.volume(action.direction, action.steps)
        root = self.windows_directory()
        executable = root / "System32" / APPS[action.app_id][0]
        if action.action == "app.launch":
            if ctypes.windll.shell32.IsUserAnAdmin():
                return "elevated_process_denied"
            if not executable.is_file():
                return "app_unavailable"
            subprocess.Popen([str(executable)], shell=False, cwd=str(executable.parent),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "launched"
        return self.activate(action.app_id, root)

    @staticmethod
    def windows_directory():
        buffer = ctypes.create_unicode_buffer(32768)
        if not ctypes.windll.kernel32.GetWindowsDirectoryW(buffer, len(buffer)):
            raise ctypes.WinError()
        return Path(buffer.value)

    @staticmethod
    def volume(direction, steps):
        class Mouse(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD),
                        ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]
        class Keyboard(ctypes.Structure):
            _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]
        class Payload(ctypes.Union):
            _fields_ = [("mouse", Mouse), ("keyboard", Keyboard)]
        class Input(ctypes.Structure):
            _fields_ = [("kind", wintypes.DWORD), ("payload", Payload)]
        key = {"up": 0xAF, "down": 0xAE, "toggle_mute": 0xAD}[direction]
        inputs = (Input * (steps * 2))()
        for index in range(steps * 2):
            inputs[index].kind = 1
            inputs[index].payload.keyboard = Keyboard(key, 0, 2 if index % 2 else 0, 0, 0)
        send = ctypes.windll.user32.SendInput
        send.argtypes = [wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int]
        send.restype = wintypes.UINT
        sent = send(len(inputs), inputs, ctypes.sizeof(Input))
        if sent != len(inputs):
            # Release the fixed media key if Windows accepted a partial pair.
            release = Input(1, Payload(keyboard=Keyboard(key, 0, 2, 0, 0)))
            send(1, ctypes.byref(release), ctypes.sizeof(Input))
            return "os_action_failed"
        return "volume_sent"

    @staticmethod
    def activate(app_id, windows_root):
        kernel = ctypes.windll.kernel32
        user = ctypes.windll.user32
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user.IsWindowVisible.argtypes = [wintypes.HWND]
        user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user.SetForegroundWindow.argtypes = [wintypes.HWND]
        programs = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x26, None, 0, programs) != 0:
            return "os_action_failed"
        package_root = Path(programs.value) / "WindowsApps"
        filename, family, process_names = APPS[app_id]
        expected = str(windows_root / "System32" / filename).casefold()
        found = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def visit(hwnd, _param):
            if not user.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD()
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            handle = kernel.OpenProcess(0x1000, False, pid.value)
            if not handle:
                return True
            try:
                buffer = ctypes.create_unicode_buffer(32768)
                size = wintypes.DWORD(len(buffer))
                if not kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                    return True
                image = Path(buffer.value)
                allowed_package = False
                try:
                    relative = image.relative_to(package_root)
                    allowed_package = (relative.parts[0].casefold().startswith(family.casefold())
                                       and image.name.casefold() in process_names)
                except ValueError:
                    pass
                if str(image).casefold() == expected or allowed_package:
                    found.append(hwnd)
                    return False
                return True
            finally:
                kernel.CloseHandle(handle)

        callback = callback_type(visit)
        user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
        user.EnumWindows(callback, 0)
        if not found:
            return "window_not_found"
        user.ShowWindow(found[0], 9)
        return "activated" if user.SetForegroundWindow(found[0]) else "activation_denied"
