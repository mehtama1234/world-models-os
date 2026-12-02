"""Set an address-space/process-commit ceiling before accepting model input."""

import sys


def limit_memory(size):
    if sys.platform != "win32":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (size, size))
        return
    import ctypes
    from ctypes import wintypes
    from ctypes import c_size_t, c_ulonglong

    class Basic(ctypes.Structure):
        _fields_ = [
            ("process_time", c_ulonglong),
            ("job_time", c_ulonglong),
            ("flags", wintypes.DWORD),
            ("min_working", c_size_t),
            ("max_working", c_size_t),
            ("active", wintypes.DWORD),
            ("affinity", c_size_t),
            ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("basic", Basic),
            ("io", c_ulonglong * 6),
            ("process_memory", c_size_t),
            ("job_memory", c_size_t),
            ("peak_process", c_size_t),
            ("peak_job", c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    info = Extended()
    info.basic.flags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    info.process_memory = size
    if not job or not kernel.SetInformationJobObject(
        job, 9, ctypes.byref(info), ctypes.sizeof(info)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.AssignProcessToJobObject(job, wintypes.HANDLE(-1)):
        raise ctypes.WinError(ctypes.get_last_error())
    # The worker owns the handle until its single evaluation finishes.
