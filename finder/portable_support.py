"""Resolve optional tools relative to the application before using system tools."""
import os
from pathlib import Path
import shutil


def node_executable(root):
    bundled = Path(root) / 'runtime/node/node.exe'
    return str(bundled) if bundled.is_file() else shutil.which('node')


def browser_executable(config):
    configured = config.get('browser_path', '')
    if configured and Path(configured).is_file():
        return str(Path(configured))
    for variable in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
        base = os.environ.get(variable)
        if not base:
            continue
        for relative in ('Microsoft/Edge/Application/msedge.exe', 'Google/Chrome/Application/chrome.exe'):
            candidate = Path(base) / relative
            if candidate.is_file():
                return str(candidate)
    return ''
