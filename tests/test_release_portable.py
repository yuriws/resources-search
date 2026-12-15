import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import release_portable


class ReleaseTests(unittest.TestCase):
    def test_publish_restores_version_tag_from_temporary_draft_tag(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'dist').mkdir()
            (root / 'docs').mkdir()
            (root / 'docs/release-notes.md').write_text('release', encoding='utf-8')
            names = ['resources-search-0.2.0-windows-x64.zip',
                     'resources-search-0.2.0-source.zip', 'SHA256SUMS.txt']
            assets = []
            for name in names:
                data = name.encode()
                (root / 'dist' / name).write_bytes(data)
                assets.append({'name': name, 'size': len(data),
                               'digest': 'sha256:' + hashlib.sha256(data).hexdigest()})
            state = {'id': 123, 'draft': True, 'tag_name': 'untagged-temporary',
                     'upload_url': 'https://uploads.github.com/example{?name}',
                     'html_url': 'https://github.com/example/releases/tag/untagged-temporary'}

            def github(request, timeout):
                if request.method == 'GET' and request.full_url.endswith('/assets'):
                    result = assets
                elif request.method == 'GET':
                    result = state
                elif request.method == 'PATCH':
                    state.update(json.loads(request.data))
                    state['html_url'] = 'https://github.com/example/releases/tag/' + state['tag_name']
                    result = state
                else:
                    raise AssertionError('Unexpected request: ' + request.method)
                response = io.BytesIO(json.dumps(result).encode())
                response.status = 200
                return response

            with patch.object(release_portable, 'ROOT', root), \
                    patch.object(release_portable, 'urlopen', side_effect=github), \
                    patch.dict(os.environ, {'GH_TOKEN': 'test-only',
                                            'GITHUB_REPOSITORY': 'example/repo', 'GITHUB_SHA': 'abc'}), \
                    contextlib.redirect_stdout(io.StringIO()):
                release_portable.main()
            self.assertFalse(state['draft'])
            self.assertEqual(state['tag_name'], 'v0.2.0')


if __name__ == '__main__':
    unittest.main()
