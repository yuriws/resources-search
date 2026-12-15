"""Exercise the actual ZIP with system Python/Node removed from PATH."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from portable import create_job
from finder.portable_support import browser_executable


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def wait_json(url, process, timeout=20):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    while process.poll() is None and time.monotonic() < deadline:
        try:
            with opener.open(url, timeout=.8) as response:
                return json.load(response)
        except OSError:
            time.sleep(.1)
    raise RuntimeError(f'Process did not become ready: {url}')


def run(archive_path):
    with tempfile.TemporaryDirectory(prefix='便携 smoke ') as folder:
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(folder)
        root = next(Path(folder).iterdir())
        manifest = json.loads((root / 'BUILD-MANIFEST.json').read_text(encoding='utf-8'))
        for relative, expected in manifest['files'].items():
            with (root / relative).open('rb') as stream:
                assert hashlib.file_digest(stream, 'sha256').hexdigest() == expected, relative
        assert not (root / 'config.json').exists()
        assert not (root / 'data').exists()
        assert not (root / 'runtime/opencli-state').exists()
        env = dict(os.environ, PATH=os.environ['SystemRoot'] + '/System32;' + os.environ['SystemRoot'], PYTHONIOENCODING='utf-8',
                   OPENCLI_CONFIG_DIR=str(root / 'runtime/opencli-state'))
        env.pop('PYTHONHOME', None)
        env.pop('PYTHONPATH', None)
        python = root / 'runtime/python/python.exe'
        node = root / 'runtime/node/node.exe'
        result = subprocess.run([str(python), '-c', 'import sys,ssl,sqlite3,ctypes,json,app,finder.network; print(sys.version.split()[0])'], cwd=root, env=env, capture_output=True, timeout=10, check=True)
        assert result.stdout.strip() == b'3.12.10'
        result = subprocess.run([str(node), '--version'], cwd=root, env=env, capture_output=True, timeout=10, check=True)
        assert result.stdout.strip() == b'v24.21.0'
        result = subprocess.run([str(node), str(root / 'node_modules/@jackwener/opencli/dist/src/main.js'), '--help'], cwd=root, env=env, capture_output=True, timeout=15)
        if result.returncode:
            raise RuntimeError((result.stdout + result.stderr).decode('utf-8', 'replace'))
        subprocess.run([os.environ['COMSPEC'], '/d', '/c', str(root / 'start.cmd'), '--help'], cwd=root, env=env, capture_output=True, timeout=10, check=True)
        app_port, serp_port, pan_port = free_port(), free_port(), free_port()
        kernel, job = create_job()
        processes, logs = [], []
        try:
            def launch(command, cwd, process_env=env):
                log = tempfile.TemporaryFile()
                logs.append(log)
                process = subprocess.Popen(command, cwd=cwd, env=process_env, stdout=log, stderr=log)
                processes.append(process)
                if not kernel.AssignProcessToJobObject(job, int(process._handle)):
                    raise RuntimeError('Cannot own smoke-test process')
                return process
            serp = launch([str(root / 'runtime/openserp/openserp.exe'), 'serve', '--host', '127.0.0.1', '--port', str(serp_port), '--browser-path', browser_executable({}), '--insecure=false', '--timeout', '14', '--max_retries', '0'], root / 'runtime/openserp')
            assert wait_json(f'http://127.0.0.1:{serp_port}/health', serp)
            pan_env = dict(env, PORT=str(pan_port), GIN_MODE='release', CACHE_PATH=str(root / 'data/pansou-cache'), ENABLED_PLUGINS='labi', CHANNELS='txtyzy')
            pan = launch([str(root / 'runtime/pansou/pansou.exe')], root / 'runtime/pansou', pan_env)
            assert wait_json(f'http://127.0.0.1:{pan_port}/api/health', pan)
            app = launch([str(python), '-u', str(root / 'portable.py'), '--no-browser', '--no-services', '--port', str(app_port)], root)
            assert wait_json(f'http://127.0.0.1:{app_port}/api/tasks', app) == {'tasks': []}
            worker = subprocess.run([str(python), '-c', f'from finder.network import request_json; assert request_json("http://127.0.0.1:{app_port}/api/tasks",timeout=5)=={{"tasks":[]}}; print("worker ok")'], cwd=root, env=env, capture_output=True, timeout=10, check=True)
            assert b'worker ok' in worker.stdout
            duplicate = subprocess.run([str(python), str(root / 'portable.py'), '--no-browser', '--no-services', '--port', str(app_port)], cwd=root, env=env, capture_output=True, timeout=10, check=True)
            assert b'already running' in duplicate.stdout
            app.terminate()
            app.wait(timeout=10)
            deadline = time.monotonic() + 5
            while True:
                with socket.socket() as sock:
                    if sock.connect_ex(('127.0.0.1', app_port)) != 0:
                        break
                assert time.monotonic() < deadline, 'Launcher left app behind'
                time.sleep(.1)
            print(json.dumps({'manifest_files': len(manifest['files']), 'python': '3.12.10', 'node': '24.21.0',
                              'checks': ['clean archive', 'Chinese and space path', 'empty runtime PATH', 'start.cmd', 'OpenCLI loads',
                                         'OpenSERP health', 'PanSou health', 'app HTTP', 'isolated network worker', 'duplicate launch', 'forced close cleanup']}, ensure_ascii=True), flush=True)
        except BaseException:
            for index, log in enumerate(logs):
                log.seek(0)
                print(f'Smoke process {index}:', json.dumps(log.read().decode('utf-8', 'replace')[-8000:], ensure_ascii=True), flush=True)
            raise
        finally:
            kernel.CloseHandle(job)
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=10)
            for log in logs:
                log.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    run(parser.parse_args().archive.resolve())
