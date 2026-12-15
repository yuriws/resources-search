"""Install upstream tools locally; no global runtime or browser changes."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / "runtime"


def download(url, target, digest=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        print("下载", target.name, flush=True)
        req = urllib.request.Request(url, headers={"User-Agent": "ResourceFinder-Setup/0.1"})
        with urllib.request.urlopen(req, timeout=120) as response, target.open("wb") as output:
            shutil.copyfileobj(response, output)
    if digest and hashlib.file_digest(target.open("rb"), "sha256").hexdigest() != digest:
        raise RuntimeError(f"{target.name} 校验失败，请移除此文件后重新运行")


def openserp():
    archive = RUNTIME / "downloads/openserp-windows-amd64-0.8.22.tgz"
    download("https://github.com/karust/openserp/releases/download/v0.8.22/" + archive.name,
             archive, "d2c3bb48e5df2b71c557061a60d626f77ab7ae9c8e8d40a514927219ec9e0c76")
    destination = RUNTIME / "openserp"
    destination.mkdir(exist_ok=True)
    with tarfile.open(archive) as source:
        source.extractall(destination, filter="data")
    print("OpenSERP 已就绪", flush=True)


def opencli():
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        raise RuntimeError("安装 OpenCLI 需要 Node.js >=20.18.1")
    subprocess.run([npm, "install", "--ignore-scripts", "--no-audit", "--no-fund", "--cache", str(RUNTIME / "npm-cache")], cwd=ROOT, check=True)
    print("OpenCLI 已就绪；浏览器桥接扩展另行连接", flush=True)


def pansou():
    exe = RUNTIME / "pansou/pansou.exe"
    if exe.exists():
        print("PanSou 已存在", flush=True)
        return
    go = str(RUNTIME / "go125/go/bin/go.exe") if (RUNTIME / "go125/go/bin/go.exe").exists() else None
    if not go:
        with urllib.request.urlopen("https://go.dev/dl/?mode=json&include=all", timeout=30) as response:
            releases = json.load(response)
        release = next(x for x in releases if x["version"] == "go1.25.0")
        asset = next(x for x in release["files"] if x["os"] == "windows" and x["arch"] == "amd64" and x["kind"] == "archive")
        archive = RUNTIME / "downloads" / asset["filename"]
        download("https://go.dev/dl/" + asset["filename"], archive, asset["sha256"])
        with zipfile.ZipFile(archive) as source:
            source.extractall(RUNTIME / "go125")
        go = str(RUNTIME / "go125/go/bin/go.exe")
    commit = "221665fb2c9279f22af4684ea2d8c0c331eac1cc"
    archive = RUNTIME / "downloads/pansou-source.zip"
    download("https://codeload.github.com/fish2018/pansou/zip/" + commit, archive)
    with zipfile.ZipFile(archive) as source:
        source.extractall(RUNTIME / "src")
    folder = RUNTIME / "src" / ("pansou-" + commit)
    main_file = folder / "main.go"
    main_text = main_file.read_text(encoding="utf-8")
    original_bind = 'Addr:         ":" + port,'
    if original_bind not in main_text:
        raise RuntimeError("PanSou 监听地址格式改变，请检查后重新适配")
    main_file.write_text(main_text.replace(original_bind, 'Addr:         "127.0.0.1:" + port,'), encoding="utf-8")
    exe.parent.mkdir(exist_ok=True)
    print("构建 PanSou", flush=True)
    env = dict(os.environ)
    env.setdefault("GOPROXY", "https://goproxy.cn,https://proxy.golang.org,direct")
    for scheme, address in urllib.request.getproxies().items():
        if scheme in {"http", "https"}:
            env.setdefault(scheme.upper() + "_PROXY", address)
    for key, subdir in [("GOCACHE", "go-cache"), ("GOMODCACHE", "go-modules"), ("GOTMPDIR", "go-tmp")]:
        cache = RUNTIME / subdir
        cache.mkdir(exist_ok=True)
        env[key] = str(cache)
    subprocess.run([go, "build", "-buildvcs=false", "-o", str(exe), "."], cwd=folder, env=env, check=True)
    shutil.copy2(folder / "LICENSE", exe.parent / "LICENSE")
    print("PanSou 已就绪", flush=True)


if __name__ == "__main__":
    RUNTIME.mkdir(exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {name: pool.submit(fn) for name, fn in [("OpenCLI", opencli), ("OpenSERP", openserp), ("PanSou", pansou)]}
        failed = []
        for name, future in futures.items():
            try:
                future.result()
            except Exception as exc:
                failed.append(name)
                print(name, "安装失败：", str(exc), flush=True)
    raise SystemExit(1 if failed else 0)
