import atexit
import os
from pathlib import Path
import subprocess
import time

from .network import request_json
from .proxy import run_local_command


class Services:
    def __init__(self, root, config):
        self.root, self.config = Path(root), config
        self.processes, self.logs = [], []
        atexit.register(self.close)

    def launch(self, args, cwd, env, log_name):
        log_path = self.root / "data" / log_name
        log_path.parent.mkdir(exist_ok=True)
        log = log_path.open("ab")
        self.logs.append(log)
        proc = subprocess.Popen(args, cwd=cwd, env=env, stdout=log, stderr=log, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.processes.append(proc)

    def start(self):
        env = dict(os.environ)
        runtime = self.root / "runtime"
        openserp = runtime / "openserp/openserp.exe"
        if openserp.exists() and self.config.get("openserp_url") == "http://127.0.0.1:17000" and not self.ready("http://127.0.0.1:17000/health"):
            from .portable_support import browser_executable
            browser = browser_executable(self.config)
            args = [str(openserp), "serve", "--host", "127.0.0.1", "--port", "17000", "--browser-path", browser, "--insecure=false", "--timeout", "14", "--max_retries", "0"]
            self.launch(args, runtime / "openserp", env, "openserp.log")
        pansou = runtime / "pansou/pansou.exe"
        if pansou.exists() and self.config.get("pansou_url") == "http://127.0.0.1:18888" and not self.ready("http://127.0.0.1:18888/api/health"):
            self._launch_pansou()

    def _launch_pansou(self):
        env = dict(os.environ)
        local_env = dict(env, PORT="18888", GIN_MODE="release", CACHE_PATH=str(self.root / "data/pansou-cache"),
                         ENABLED_PLUGINS=",".join(self.config.get("pansou_plugins", ["labi", "zhizhen", "shandian", "duoduo", "muou"])),
                         CHANNELS=",".join(self.config.get("telegram_channels", ["txtyzy", "peccxinpd", "tgsearchers7"])),
                         PLUGIN_TIMEOUT="15", ASYNC_RESPONSE_TIMEOUT="5", ASYNC_LOG_ENABLED="false")
        proxy = self.config.get("telegram_proxy")
        if proxy:
            for key in ("PROXY", "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                local_env[key] = proxy
            bypass = list(dict.fromkeys([*env.get("NO_PROXY", "").split(","), "127.0.0.1", "localhost", "::1"]))
            local_env["NO_PROXY"] = local_env["no_proxy"] = ",".join(x for x in bypass if x)
        self.launch([str(self.root / "runtime/pansou/pansou.exe")], self.root / "runtime/pansou", local_env, "pansou.log")

    def _stop_pansou(self):
        """Stop only the process whose executable is this project's PanSou."""
        expected = (self.root / 'runtime/pansou/pansou.exe').resolve()
        for process in self.processes:
            if process.poll() is None and Path(process.args[0]).resolve() == expected:
                process.terminate()
                process.wait(timeout=3)
                return
        if os.name != 'nt':
            if self.ready('http://127.0.0.1:18888/api/health'):
                raise OSError('Cannot identify external PanSou process')
            return
        sockets = run_local_command(['netstat', '-ano', '-p', 'tcp'])
        pids = {int(parts[4]) for line in sockets.splitlines()
                if len(parts := line.split()) == 5 and parts[0] == 'TCP'
                and parts[1] in {'127.0.0.1:18888', '0.0.0.0:18888', '[::]:18888', '[::1]:18888'}
                and parts[3] == 'LISTENING'}
        if not pids:
            return
        if len(pids) != 1:
            raise OSError('Ambiguous service listener')
        self._stop_verified_windows_process(pids.pop(), expected)

    @staticmethod
    def _stop_verified_windows_process(pid, expected):
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel.TerminateProcess.restype = wintypes.BOOL
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x1000 | 0x0001 | 0x00100000, False, pid)
        if not handle:
            raise OSError('Cannot manage PanSou process')
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buffer))
            if not kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)) or Path(buffer.value).resolve() != expected:
                raise OSError('Listener is not this project PanSou executable')
            if not kernel.TerminateProcess(handle, 0) or kernel.WaitForSingleObject(handle, 3000) != 0:
                raise OSError('PanSou process did not stop')
        finally:
            kernel.CloseHandle(handle)

    def apply_telegram_proxy(self, proxy):
        base = self.config.get('pansou_url', 'http://127.0.0.1:18888').rstrip('/')
        if base != 'http://127.0.0.1:18888' or not (self.root / 'runtime/pansou/pansou.exe').is_file():
            return {'state': 'restart_required', 'message': '配置已保存，频道直连已更新；当前 PanSou 无法由本项目重启，请手动更新并重启该服务'}
        self.config['telegram_proxy'] = proxy
        try:
            self._stop_pansou()
            self._launch_pansou()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if self.ready(base + '/api/health'):
                    return {'state': 'applied', 'message': '配置已保存，频道请求已更新，PanSou 已重启；可测试 Telegram 连接后开始新的查找'}
                time.sleep(.15)
        except (OSError, subprocess.SubprocessError):
            pass
        return {'state': 'restart_required', 'message': '配置已保存，频道直连已更新；PanSou 未能重启，请重启项目服务后再查询'}

    @staticmethod
    def ready(url):
        try:
            request_json(url, timeout=1)
            return True
        except Exception:
            return False

    def close(self):
        for process in self.processes:
            if process.poll() is None:
                process.terminate()
        for log in self.logs:
            log.close()
