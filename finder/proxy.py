"""Discover local HTTP proxy endpoints without changing system settings."""
from concurrent.futures import ThreadPoolExecutor
import csv
import io
import ipaddress
import locale
import os
import subprocess
from urllib.parse import urlsplit

from .network import fetch_page

PROXY_PROCESSES = {'flclashcore.exe', 'clash.exe', 'clash-win64.exe', 'clash-meta.exe',
                   'mihomo.exe', 'verge-mihomo.exe', 'sing-box.exe', 'v2ray.exe', 'xray.exe',
                   'hysteria.exe', 'sslocal.exe', 'shadowsocks.exe'}


def normalize_proxy(value):
    if not isinstance(value, str) or len(value) > 240:
        raise ValueError('请输入本机 HTTP 代理地址，例如 127.0.0.1:7890')
    value = value.strip()
    if not value:
        return ''
    if '://' not in value:
        value = 'http://' + value
    parts = urlsplit(value)
    try:
        host, port = parts.hostname, parts.port
        local = host == 'localhost' or ipaddress.ip_address(host).is_loopback
    except (ValueError, TypeError):
        local, port = False, None
    if (parts.scheme not in {'http', 'https'} or not local or not port or parts.username is not None
            or parts.password is not None or parts.path not in {'', '/'} or parts.query or parts.fragment):
        raise ValueError('仅支持不含账号密码的本机 HTTP(S) 代理，请检查地址和端口；SOCKS 端口不能直接使用')
    host = f'[{host}]' if ':' in host else host
    return f'{parts.scheme}://{host}:{port}'


def parse_system_proxy(value):
    if not isinstance(value, str):
        return []
    values = dict(part.split('=', 1) for part in value.split(';') if '=' in part)
    raw = [values.get('https'), values.get('http')] if values else [value]
    result = []
    for item in raw:
        if item:
            try:
                url = normalize_proxy(item)
                if url and url not in result:
                    result.append(url)
            except ValueError:
                pass
    return result


def run_local_command(args):
    return subprocess.run(args, capture_output=True, text=True, encoding=locale.getpreferredencoding(False),
                          errors='replace', timeout=3, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                          check=True).stdout


def parse_proxy_listeners(processes, sockets):
    known = {row[1]: row[0] for row in csv.reader(io.StringIO(processes))
             if len(row) > 1 and row[0].lower() in PROXY_PROCESSES}
    result = []
    for line in sockets.splitlines():
        parts = line.split()
        if len(parts) != 5 or parts[0] != 'TCP' or parts[3] != 'LISTENING' or parts[4] not in known:
            continue
        host, _, port = parts[1].rpartition(':')
        if host not in {'0.0.0.0', '127.0.0.1', '[::]', '[::1]'}:
            continue
        endpoint = ('http://127.0.0.1:' if host in {'0.0.0.0', '127.0.0.1'} else 'http://[::1]:') + port
        row = (endpoint, known[parts[4]])
        if row not in result:
            result.append(row)
    return result


def discover_candidates():
    candidates = []
    for key in ('HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY', 'http_proxy', 'ALL_PROXY', 'all_proxy'):
        if os.environ.get(key):
            candidates.append((os.environ[key], '环境变量 ' + key))
    if os.name == 'nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Internet Settings') as key:
                if winreg.QueryValueEx(key, 'ProxyEnable')[0]:
                    for url in parse_system_proxy(winreg.QueryValueEx(key, 'ProxyServer')[0]):
                        candidates.append((url, 'Windows 系统代理'))
        except OSError:
            pass
        try:
            processes = run_local_command(['tasklist', '/FO', 'CSV', '/NH'])
            sockets = run_local_command(['netstat', '-ano', '-p', 'tcp'])
            candidates.extend((url, '代理软件 ' + name) for url, name in parse_proxy_listeners(processes, sockets))
        except (OSError, subprocess.SubprocessError):
            pass
    return candidates


def probe_proxy(value):
    proxy = normalize_proxy(value)
    try:
        page = fetch_page('https://t.me/s/tgsearchers7', timeout=5, proxy=proxy or None)
        reachable = page.get('status') == 200 and 'tgme_' in page.get('html', '')
        return {'reachable': reachable, 'message': 'Telegram 公开频道可访问' if reachable else '响应不是可识别的 Telegram 公开页面'}
    except Exception:
        return {'reachable': False, 'message': '未能通过此地址访问 Telegram；可能未开启、端口不支持 HTTP 或节点不可达'}


def detect_proxy(current=''):
    candidates = []
    for value, source in [*( [(current, '当前项目配置')] if current else []), *discover_candidates()]:
        try:
            url = normalize_proxy(value)
        except ValueError:
            continue
        if not url:
            continue
        existing = next((row for row in candidates if row['url'] == url), None)
        if existing:
            existing['sources'].append(source)
        elif len(candidates) < 6:
            candidates.append({'url': url, 'sources': [source]})
    with ThreadPoolExecutor(max_workers=3) as pool:
        for row, status in zip(candidates, pool.map(probe_proxy, [row['url'] for row in candidates])):
            row.update(status)
    selected = next((row['url'] for row in candidates if row['reachable']), '')
    return {'candidates': candidates, 'selected': selected,
            'message': '已检测到可访问 Telegram 的本机代理，请确认后保存' if selected else
            '未检测到可用的本机 HTTP 代理；请开启代理软件或手动填写。TUN、PAC 和不提供 HTTP 端口的代理可能无法自动识别'}
