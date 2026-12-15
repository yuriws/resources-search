"""Windows console launcher. The job owns only this launcher's app descendants."""
import argparse
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent


def create_job():
    class Basic(ctypes.Structure):
        _fields_ = [('process_time', ctypes.c_longlong), ('job_time', ctypes.c_longlong),
                    ('flags', wintypes.DWORD), ('minimum', ctypes.c_size_t), ('maximum', ctypes.c_size_t),
                    ('active', wintypes.DWORD), ('affinity', ctypes.c_size_t),
                    ('priority', wintypes.DWORD), ('scheduling', wintypes.DWORD)]

    class IO(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in ('read_ops', 'write_ops', 'other_ops', 'read_bytes', 'write_bytes', 'other_bytes')]

    class Extended(ctypes.Structure):
        _fields_ = [('basic', Basic), ('io', IO), ('process_memory', ctypes.c_size_t),
                    ('job_memory', ctypes.c_size_t), ('peak_process', ctypes.c_size_t), ('peak_job', ctypes.c_size_t)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    info = Extended()
    info.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        error = ctypes.WinError(ctypes.get_last_error())
        kernel.CloseHandle(job)
        raise error
    return kernel, job


def open_when_ready(child, port):
    # Browser starts from the launcher, outside the job, so closing the app
    # cannot terminate the user's browser window.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(100):
        if child.poll() is not None:
            return
        try:
            with opener.open(f'http://127.0.0.1:{port}/', timeout=.5) as response:
                if response.status == 200:
                    webbrowser.open(f'http://127.0.0.1:{port}/')
                    return
        except OSError:
            pass
        time.sleep(.2)


def main():
    if '--child' in sys.argv:
        sys.argv.remove('--child')
        if sys.stdin.buffer.readline() != b'go\n':
            return 1
        from app import main as app_main
        app_main()
        return 0
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=17860)
    parser.add_argument('--no-services', action='store_true')
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('Portable launcher requires Windows. Use python app.py on other systems.')
    import msvcrt
    state = ROOT / 'data'
    state.mkdir(exist_ok=True)
    with (state / 'portable.lock').open('a+b') as lock:
        if os.fstat(lock.fileno()).st_size == 0:
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            print('Resource Finder is already running from this folder. Use its existing window.', flush=True)
            return 0
        kernel, job = create_job()
        child = None
        try:
            command = [sys.executable, str(Path(__file__).resolve()), '--child', '--port', str(args.port)]
            if args.no_services:
                command.append('--no-services')
            child = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE,
                                     creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
            if not kernel.AssignProcessToJobObject(job, int(child._handle)):
                raise ctypes.WinError(ctypes.get_last_error())
            child.stdin.write(b'go\n')
            child.stdin.close()
            print('Keep this window open. Press Ctrl+C or close it to stop Resource Finder.', flush=True)
            if not args.no_browser:
                threading.Thread(target=open_when_ready, args=(child, args.port), daemon=True).start()
            try:
                return child.wait()
            except KeyboardInterrupt:
                return 0
        finally:
            kernel.CloseHandle(job)
            if child is not None:
                if child.poll() is None:
                    child.terminate()
                child.wait(timeout=10)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, subprocess.SubprocessError) as exc:
        print(f'Cannot start Resource Finder: {exc}\nCheck the port, folder permissions and bundled runtime.', file=sys.stderr)
        raise SystemExit(1)
