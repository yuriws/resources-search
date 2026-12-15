"""Build Windows x64 ZIP from an explicit allowlist. Run with Python 3.12+."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
VERSION = '0.2.0'
NAME = f'resources-search-{VERSION}-windows-x64'
TOP_LEVEL = {'README.md', 'THIRD_PARTY.md', 'LICENSE', '.gitignore', 'app.py', 'portable.py',
             'start.cmd', 'setup.cmd', 'setup_tools.py', 'package.json', 'package-lock.json', 'config.example.json'}
SOURCE_DIRS = {'finder', 'static', 'tests', 'scripts'}
DOCS = {'docs/portable.md', 'docs/portable-validation.md', 'docs/release-notes.md', '.github/workflows/portable.yml'}
NODE_SHA = 'ba4e6d110e8c1592a1ecd390f6b05f3da124b13871a5be62b341a07a853c6c32'


def source_files(root=ROOT):
    root = Path(root)
    candidates = list(root.iterdir())
    for directory in sorted(SOURCE_DIRS):
        candidates.extend((root / directory).rglob('*'))
    candidates.extend(root / name for name in sorted(DOCS))
    for path in sorted(set(candidates)):
        relative = path.relative_to(root)
        if path.is_symlink() or not path.is_file() or any((root.joinpath(*relative.parts[:i])).is_symlink() for i in range(1, len(relative.parts))):
            continue
        if any(part in {'__pycache__', '.git', 'node_modules', 'runtime', 'data', 'build', 'dist'} for part in relative.parts):
            continue
        if path.suffix in {'.pyc', '.log'}:
            continue
        if relative.as_posix() in DOCS or (len(relative.parts) == 1 and path.name.lower() in {name.lower() for name in TOP_LEVEL}) or relative.parts[0] in SOURCE_DIRS:
            yield path


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def download(url, target, sha=None):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        print('Download:', target.name, flush=True)
        temporary = target.with_suffix(target.suffix + '.part')
        request = urllib.request.Request(url, headers={'User-Agent': 'ResourceFinder-Build/0.2'})
        with urllib.request.urlopen(request, timeout=120) as response, temporary.open('wb') as output:
            shutil.copyfileobj(response, output)
        temporary.replace(target)
    if sha and digest(target) != sha:
        raise RuntimeError(f'Checksum mismatch: {target}')
    return target


def copy_file(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def go_notices(stage):
    """Keep module copyright/license files with redistributed Go binaries."""
    go = ROOT / 'runtime/go125/go/bin/go.exe'
    modules = set()
    for name in ('openserp', 'pansou'):
        output = subprocess.check_output([str(go), 'version', '-m', str(stage / f'runtime/{name}/{name}.exe')], text=True)
        (stage / f'licenses/{name}-build-info.txt').write_text(output, encoding='utf-8')
        for line in output.splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0] == 'dep':
                modules.add((parts[1], parts[2]))

    def collect(module):
        name, version = module
        escaped = ''.join('!' + c.lower() if c.isupper() else c for c in name)
        local = ROOT / 'runtime/go-modules' / f'{escaped}@{version}'
        module_id = hashlib.sha256(f'{name}@{version}'.encode()).hexdigest()[:16]
        destination = stage / 'licenses/go-modules' / module_id
        def notice_target(relative):
            short_id = hashlib.sha256(relative.as_posix().encode()).hexdigest()[:12]
            return destination / f'{short_id}-{relative.name[:32]}'
        count = 0
        def notice(name):
            return name.upper().startswith(('LICENSE', 'COPYING', 'NOTICE', 'COPYRIGHT', 'AUTHORS'))
        if local.is_dir():
            for path in local.rglob('*'):
                if path.is_file() and notice(path.name):
                    copy_file(path, notice_target(path.relative_to(local)))
                    count += 1
        else:
            archive = download(f'https://goproxy.cn/{escaped}/@v/{version}.zip',
                               ROOT / 'runtime/downloads/module-notices' / (hashlib.sha256(f'{name}@{version}'.encode()).hexdigest() + '.zip'))
            with zipfile.ZipFile(archive) as source:
                for item in source.infolist():
                    relative = Path(*item.filename.split('/')[len(name.split('/')):])
                    # Module zip root is module/path@version/, including slashful names.
                    prefix = f'{name}@{version}/'
                    if item.filename.startswith(prefix):
                        relative = Path(item.filename[len(prefix):])
                    if '..' in relative.parts or relative.is_absolute() or item.is_dir() or not notice(relative.name):
                        continue
                    target = notice_target(relative)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(source.read(item))
                    count += 1
        if not count:
            # Some Go forks omit a standalone LICENSE while retaining the Go
            # copyright/license headers in source. Preserve the entire published
            # module archive and its attribution context rather than inventing a
            # license for it. The Go license is also shipped separately.
            archive = download(f'https://goproxy.cn/{escaped}/@v/{version}.zip',
                               ROOT / 'runtime/downloads/module-notices' / (hashlib.sha256(f'{name}@{version}'.encode()).hexdigest() + '.zip'))
            copy_file(archive, destination / 'upstream-source.zip')
            (destination / 'NOTICE.txt').write_text('This upstream module has no standalone LICENSE file in its module archive. '
                'The original source archive is included to preserve its file-level copyright notices, license references and credits. '
                'See also licenses/Go-LICENSE.txt for the Go authors license. No replacement license is asserted by this project.\n', encoding='utf-8')
        (destination / 'MODULE.txt').write_text(f'{name}\n{version}\nhttps://pkg.go.dev/{name}@{version}\n', encoding='utf-8')

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(collect, sorted(modules)))
    copy_file(ROOT / 'runtime/go125/go/LICENSE', stage / 'licenses/Go-LICENSE.txt')


def build(output):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    lock = json.loads((ROOT / 'scripts/runtime-lock.json').read_text(encoding='utf-8'))
    with tempfile.TemporaryDirectory(prefix='resource-finder-build-', dir=output) as temporary:
        stage = Path(temporary) / NAME
        stage.mkdir()
        for path in source_files():
            copy_file(path, stage / path.relative_to(ROOT))
        source_archive = output / f'resources-search-{VERSION}-source.zip'
        with zipfile.ZipFile(source_archive, 'w', zipfile.ZIP_DEFLATED) as archive:
            for path in source_files():
                archive.write(path, path.relative_to(ROOT))
        python = download(lock['python']['url'], ROOT / 'runtime/downloads' / lock['python']['filename'], lock['python']['sha256'])
        with zipfile.ZipFile(python) as archive:
            archive.extractall(stage / 'runtime/python')
        # CPython's Windows _pth parser requires native separators for parent
        # traversal; ../.. resolves incorrectly to runtime/ in this build.
        (stage / 'runtime/python/python312._pth').write_text('python312.zip\n.\n..\\..\n', encoding='utf-8')
        node = ROOT / 'runtime/downloads/node-v24.21.0.exe'
        system_node = shutil.which('node')
        if not node.exists() and system_node and digest(system_node) == NODE_SHA:
            copy_file(Path(system_node), node)
        download('https://nodejs.org/dist/v24.21.0/win-x64/node.exe', node, NODE_SHA)
        copy_file(node, stage / 'runtime/node/node.exe')
        node_license = download('https://raw.githubusercontent.com/nodejs/node/v24.21.0/LICENSE', ROOT / 'runtime/downloads/node-v24.21.0-LICENSE')
        copy_file(node_license, stage / 'runtime/node/LICENSE')
        openserp = download('https://github.com/karust/openserp/releases/download/v0.8.22/openserp-windows-amd64-0.8.22.tgz',
                            ROOT / 'runtime/downloads/openserp-windows-amd64-0.8.22.tgz',
                            'd2c3bb48e5df2b71c557061a60d626f77ab7ae9c8e8d40a514927219ec9e0c76')
        with tarfile.open(openserp) as archive:
            archive.extractall(stage / 'runtime/openserp', filter='data')
        license_path = ROOT / 'runtime/openserp-upstream/openserp-0.8.22/LICENSE'
        if not license_path.exists():
            license_path = download('https://raw.githubusercontent.com/karust/openserp/v0.8.22/LICENSE', ROOT / 'runtime/downloads/openserp-LICENSE')
        copy_file(license_path, stage / 'runtime/openserp/LICENSE')
        for name in ('pansou.exe', 'LICENSE'):
            copy_file(ROOT / 'runtime/pansou' / name, stage / 'runtime/pansou' / name)
        if not (ROOT / 'node_modules/@jackwener/opencli/dist/src/main.js').is_file():
            raise RuntimeError('Run npm ci --ignore-scripts before packaging.')
        shutil.copytree(ROOT / 'node_modules', stage / 'node_modules',
                        ignore=shutil.ignore_patterns('.cache', '.bin', '__pycache__', '*.log'))
        (stage / 'licenses').mkdir(exist_ok=True)
        go_notices(stage)
        shutil.copy2(stage / 'docs/portable.md', stage / '使用说明.txt')
        manifest = {'version': VERSION, 'platform': 'windows-x64', 'python': lock['python'],
                    'node': '24.21.0', 'opencli': '2.1.0', 'openserp': '0.8.22',
                    'pansou_commit': '221665fb2c9279f22af4684ea2d8c0c331eac1cc',
                    'files': {path.relative_to(stage).as_posix(): digest(path)
                              for path in sorted(stage.rglob('*')) if path.is_file()}}
        (stage / 'BUILD-MANIFEST.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        target = output / f'{NAME}.zip'
        with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(stage.rglob('*')):
                if path.is_file():
                    archive.write(path, Path(NAME) / path.relative_to(stage))
    sums = output / 'SHA256SUMS.txt'
    sums.write_text(''.join(f'{digest(path)}  {path.name}\n' for path in (target, source_archive)), encoding='utf-8')
    print(target, target.stat().st_size, 'bytes', flush=True)
    print(sums.read_text(), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'dist')
    arguments = parser.parse_args()
    build(arguments.output)
