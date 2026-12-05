"""Small Win32 binding for suspended, handle-restricted Job Object processes."""

import ctypes
from ctypes import wintypes as w
import os
import subprocess
from typing import BinaryIO, Mapping, Sequence


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
    )]


class BASIC_LIMIT(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong), ("LimitFlags", w.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", w.DWORD), ("Affinity", ctypes.c_size_t),
        ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD),
    ]


class EXTENDED_LIMIT(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", BASIC_LIMIT), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


class ACCOUNTING(ctypes.Structure):
    _fields_ = [("TotalUserTime", ctypes.c_longlong), ("TotalKernelTime", ctypes.c_longlong),
                ("ThisPeriodTotalUserTime", ctypes.c_longlong), ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
                ("TotalPageFaultCount", w.DWORD), ("TotalProcesses", w.DWORD),
                ("ActiveProcesses", w.DWORD), ("TotalTerminatedProcesses", w.DWORD)]


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", w.DWORD), ("lpSecurityDescriptor", w.LPVOID), ("bInheritHandle", w.BOOL)]


class STARTUPINFO(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR),
                ("lpTitle", w.LPWSTR), ("dwX", w.DWORD), ("dwY", w.DWORD),
                ("dwXSize", w.DWORD), ("dwYSize", w.DWORD), ("dwXCountChars", w.DWORD),
                ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD), ("dwFlags", w.DWORD),
                ("wShowWindow", w.WORD), ("cbReserved2", w.WORD), ("lpReserved2", w.LPBYTE),
                ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE), ("hStdError", w.HANDLE)]


class STARTUPINFOEX(ctypes.Structure):
    _fields_ = [("StartupInfo", STARTUPINFO), ("lpAttributeList", w.LPVOID)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE), ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD)]


class Win32:
    def __init__(self) -> None:
        if os.name != "nt":
            raise OSError("Windows required")
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        declarations = {
            "CreateJobObjectW": ([w.LPVOID, w.LPCWSTR], w.HANDLE),
            "SetInformationJobObject": ([w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD], w.BOOL),
            "QueryInformationJobObject": ([w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD, w.LPDWORD], w.BOOL),
            "AssignProcessToJobObject": ([w.HANDLE, w.HANDLE], w.BOOL),
            "TerminateJobObject": ([w.HANDLE, w.UINT], w.BOOL),
            "CloseHandle": ([w.HANDLE], w.BOOL),
            "CreatePipe": ([ctypes.POINTER(w.HANDLE), ctypes.POINTER(w.HANDLE), ctypes.POINTER(SECURITY_ATTRIBUTES), w.DWORD], w.BOOL),
            "SetHandleInformation": ([w.HANDLE, w.DWORD, w.DWORD], w.BOOL),
            "CreateFileW": ([w.LPCWSTR, w.DWORD, w.DWORD, ctypes.POINTER(SECURITY_ATTRIBUTES), w.DWORD, w.DWORD, w.HANDLE], w.HANDLE),
            "InitializeProcThreadAttributeList": ([w.LPVOID, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.c_size_t)], w.BOOL),
            "UpdateProcThreadAttribute": ([w.LPVOID, w.DWORD, ctypes.c_size_t, w.LPVOID, ctypes.c_size_t, w.LPVOID, w.LPVOID], w.BOOL),
            "DeleteProcThreadAttributeList": ([w.LPVOID], None),
            "CreateProcessW": ([w.LPCWSTR, w.LPWSTR, w.LPVOID, w.LPVOID, w.BOOL, w.DWORD, w.LPVOID, w.LPCWSTR, w.LPVOID, ctypes.POINTER(PROCESS_INFORMATION)], w.BOOL),
            "ResumeThread": ([w.HANDLE], w.DWORD),
            "TerminateProcess": ([w.HANDLE, w.UINT], w.BOOL),
            "WaitForSingleObject": ([w.HANDLE, w.DWORD], w.DWORD),
            "GetProcessTimes": ([w.HANDLE, ctypes.POINTER(w.FILETIME), ctypes.POINTER(w.FILETIME), ctypes.POINTER(w.FILETIME), ctypes.POINTER(w.FILETIME)], w.BOOL),
            "GetExitCodeProcess": ([w.HANDLE, w.LPDWORD], w.BOOL),
        }
        for name, (args, result) in declarations.items():
            function = getattr(self.k, name)
            function.argtypes, function.restype = args, result

    @staticmethod
    def check(value: int | None) -> int:
        if not value:
            raise ctypes.WinError(ctypes.get_last_error())
        return value

    def close(self, handle: int | None) -> None:
        if handle:
            self.k.CloseHandle(handle)

    def create_job(self) -> int:
        job = self.check(self.k.CreateJobObjectW(None, None))
        limits = EXTENDED_LIMIT()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE, no breakaway.
        try:
            self.check(self.k.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        except BaseException:
            self.close(job)
            raise
        return job

    def active_processes(self, job: int) -> int:
        accounting = ACCOUNTING()
        self.check(self.k.QueryInformationJobObject(job, 1, ctypes.byref(accounting), ctypes.sizeof(accounting), None))
        return int(accounting.ActiveProcesses)

    def creation_time(self, process: int) -> int:
        times = [w.FILETIME() for _ in range(4)]
        self.check(self.k.GetProcessTimes(process, *(ctypes.byref(value) for value in times)))
        return int((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)

    def exit_code(self, process: int) -> int:
        result = w.DWORD()
        self.check(self.k.GetExitCodeProcess(process, ctypes.byref(result)))
        return result.value

    def suspended_process(self, argv: Sequence[str], cwd: str,
                          environment: Mapping[str, str]) -> tuple[PROCESS_INFORMATION, list[BinaryIO]]:
        import msvcrt

        security = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
        child_handles: list[int] = []
        parent_handles: list[int | None] = []
        attributes = None
        process = PROCESS_INFORMATION()
        streams: list[BinaryIO] = []
        try:
            for _ in range(2):
                read, write = w.HANDLE(), w.HANDLE()
                self.check(self.k.CreatePipe(ctypes.byref(read), ctypes.byref(write), ctypes.byref(security), 0))
                parent_handles.append(self.check(read.value))
                child_handles.append(self.check(write.value))
                self.check(self.k.SetHandleInformation(read, 1, 0))
            null = self.k.CreateFileW("NUL", 0x80000000, 3, ctypes.byref(security), 3, 0, None)
            if null == ctypes.c_void_p(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            child_handles.append(null)
            size = ctypes.c_size_t()
            self.k.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
            attributes = ctypes.create_string_buffer(size.value)
            self.check(self.k.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)))
            inherited = (w.HANDLE * 3)(*child_handles)
            self.check(self.k.UpdateProcThreadAttribute(attributes, 0, 0x20002, inherited, ctypes.sizeof(inherited), None, None))
            startup = STARTUPINFOEX()
            startup.StartupInfo.cb = ctypes.sizeof(startup)
            startup.StartupInfo.dwFlags = 0x100
            startup.StartupInfo.hStdInput = null
            startup.StartupInfo.hStdOutput, startup.StartupInfo.hStdError = child_handles[:2]
            startup.lpAttributeList = ctypes.cast(attributes, w.LPVOID)
            command = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
            block = ctypes.create_unicode_buffer("\0".join(f"{key}={value}" for key, value in sorted(environment.items())) + "\0\0")
            self.check(self.k.CreateProcessW(argv[0], command, None, None, True,
                                           0x4 | 0x400 | 0x80000 | 0x08000000,
                                           block, cwd, ctypes.byref(startup), ctypes.byref(process)))
            for index in range(2):
                fd = msvcrt.open_osfhandle(self.check(parent_handles[index]), os.O_RDONLY | os.O_BINARY)
                parent_handles[index] = None
                streams.append(os.fdopen(fd, "rb", buffering=0))
            return process, streams
        except BaseException:
            for stream in streams:
                stream.close()
            if process.hProcess:
                self.k.TerminateProcess(process.hProcess, 1)
                self.k.WaitForSingleObject(process.hProcess, 5000)
                self.close(process.hThread)
                self.close(process.hProcess)
            raise
        finally:
            if attributes is not None:
                self.k.DeleteProcThreadAttributeList(attributes)
            for handle in child_handles + parent_handles:
                self.close(handle)
