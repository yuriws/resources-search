"""Publish only verified build output from a manually dispatched GitHub job."""
import hashlib
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent


def main():
    from scripts.build_portable import VERSION
    token = os.environ['GH_TOKEN']
    repository = os.environ['GITHUB_REPOSITORY']
    commit = os.environ['GITHUB_SHA']
    tag = 'v' + VERSION
    files = [ROOT / f'dist/resources-search-{VERSION}-windows-x64.zip',
             ROOT / f'dist/resources-search-{VERSION}-source.zip', ROOT / 'dist/SHA256SUMS.txt']
    for path in files:
        if not path.is_file():
            raise RuntimeError('Missing build artifact: ' + path.name)

    def api(method, url, body=None, content_type='application/json'):
        payload = body if isinstance(body, bytes) else (json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None)
        request = Request(url, data=payload, method=method, headers={'Authorization': 'Bearer ' + token,
            'Accept': 'application/vnd.github+json', 'User-Agent': 'ResourceFinder-Release', 'Content-Type': content_type})
        with urlopen(request, timeout=300) as response:
            return json.load(response) if response.status != 204 else None

    base = f'https://api.github.com/repos/{repository}'
    notes = (ROOT / 'docs/release-notes.md').read_text(encoding='utf-8')
    try:
        release = api('GET', base + '/releases/tags/' + tag)
    except HTTPError as error:
        if error.code != 404:
            raise
        release = api('POST', base + '/releases', {'tag_name': tag, 'target_commitish': commit,
            'name': f'资源查找器 {tag} · Windows 便携版', 'body': notes, 'draft': True, 'prerelease': False})
    if not release.get('draft'):
        raise RuntimeError('This version is already published. Bump VERSION before a new release.')
    release = api('PATCH', base + f'/releases/{release["id"]}', {'target_commitish': commit})
    assets = api('GET', base + f'/releases/{release["id"]}/assets')
    for path in files:
        expected = 'sha256:' + hashlib.sha256(path.read_bytes()).hexdigest()
        existing = next((asset for asset in assets if asset['name'] == path.name), None)
        if existing and existing.get('size') == path.stat().st_size and existing.get('digest') == expected:
            print('Verified existing asset:', path.name, flush=True)
            continue
        if existing:
            # Only replace this version's three named assets while still draft.
            api('DELETE', base + f'/releases/assets/{existing["id"]}')
        upload = release['upload_url'].split('{', 1)[0] + '?name=' + quote(path.name)
        print('Uploading:', path.name, flush=True)
        asset = api('POST', upload, path.read_bytes(), 'application/octet-stream')
        if asset.get('size') != path.stat().st_size or asset.get('digest') != expected:
            raise RuntimeError('Remote checksum mismatch: ' + path.name)
        print('Verified remote SHA256:', path.name, flush=True)
    release = api('PATCH', base + f'/releases/{release["id"]}',
                  {'tag_name': tag, 'target_commitish': commit, 'draft': False, 'body': notes})
    if release.get('draft') or release.get('tag_name') != tag:
        raise RuntimeError('Published release does not have the requested version tag')
    print('Published:', release['html_url'], flush=True)


if __name__ == '__main__':
    import sys
    sys.path.insert(0, str(ROOT))
    main()
