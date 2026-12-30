import json
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from pathlib import Path

from finder.engine import Engine
from finder.server import make_server
from test_engine import FixtureTools


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = Engine(Path(self.temp.name), FixtureTools(), {})
        self.server = make_server(self.engine, Path(__file__).resolve().parents[1] / "static", port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:" + str(self.server.server_port)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.engine.pool.shutdown(wait=True)
        self.temp.cleanup()

    def post(self, path, body, origin=None):
        headers = {"Content-Type": "application/json", "X-Resource-Finder": "1"}
        if origin:
            headers["Origin"] = origin
        request = urllib.request.Request(self.base + path, json.dumps(body).encode(), headers)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as exc:
            return exc.code, json.load(exc)

    def test_retry_mode_http(self):
        status, _ = self.post('/api/tasks', {'query':'Atlas','mode':'bogus'})
        self.assertEqual(status,400)
        task = self.engine.create('Atlas',start=False,mode='quick')
        path = '/api/tasks/' + task['id'] + '/retry'
        self.assertEqual(self.post(path, {'route':'web'})[0],400)
        self.engine.run(task['id'])
        self.assertEqual(self.post(path, {'route':'unknown'})[0],400)
        code, result = self.post(path, {'route':'aggregate','mode':'deep'})
        self.assertEqual(code,200)
        self.assertEqual(result['mode'],'deep')
        self.assertEqual(result['retry_route'],'aggregate')

    def test_invalid_input_does_not_create_task(self):
        code, data = self.post("/api/tasks", {"query": " "})
        self.assertEqual(code, 400)
        self.assertIn("error", data)
        self.assertEqual(self.engine.list(), [])

    def test_manga_options_are_saved_and_invalid_options_rejected(self):
        self.engine.config['task_timeout']=.1
        code,task=self.post('/api/tasks',{'query':'百合','kind':'manga',
            'manga':{'mode':'topic','languages':['en'],'exclude_tags':['恐怖'],'min_chapters':20}})
        self.assertEqual(code,201)
        stored=self.engine.get(task['id'])
        self.assertEqual(stored['manga']['mode'],'topic')
        self.assertEqual(stored['manga']['languages'],['en'])
        self.assertEqual(stored['manga']['exclude_tags'],['Horror'])
        self.assertEqual(stored['manga']['min_chapters'],20)
        code,_=self.post('/api/tasks',{'query':'百合','kind':'manga','manga':{'min_chapters':1.5}})
        self.assertEqual(code,400)
        self.assertEqual(len(self.engine.list()),1)

    def test_cross_site_request_cannot_start_search(self):
        code, _ = self.post("/api/tasks", {"query": "红楼梦"}, origin="https://untrusted.example")
        self.assertEqual(code, 403)
        self.assertEqual(self.engine.list(), [])

    def test_manga_entry_check_uses_stored_url_and_retains_task_state(self):
        task=self.engine.create('Bloom','manga',start=False)
        self.engine._add(task['id'],[{'title':'Bloom manga','url':'https://reader.example/bloom'}],'web')
        self.engine.tasks[task['id']]['status']='completed'
        row=self.engine.get(task['id'])['candidates'][0]
        self.engine.tools.read=lambda url,**kw:{'url':url,'html':'<title>Bloom manga</title>'}
        endpoint='/api/tasks/'+task['id']+'/check-manga'
        code,result=self.post(endpoint,{'row_id':row['id'],'url':row['url']})
        self.assertEqual(code,200)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['manga_works'][0]['versions'][0]['entry_check']['state'],'unverified')
        self.assertEqual(self.post(endpoint,{'row_id':row['id'],'url':'https://other.example/'})[0],400)
        self.assertEqual(self.post(endpoint,{'row_id':row['id'],'url':row['url']},origin='https://untrusted.example')[0],403)

    def test_missing_task_and_static_traversal_are_not_served(self):
        for path in ["/api/tasks/unknown", "/../app.py", "/%2e%2e/app.py"]:
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(self.base + path)
            self.assertEqual(caught.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
