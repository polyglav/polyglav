import importlib.util
import json
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SRC = Path(__file__).resolve().parents[1] / 'src'


def _load(name):
    spec = importlib.util.spec_from_file_location(
        f'_serve_{name}_under_test', SRC / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    import sys
    sys.path.insert(0, str(SRC))
    spec.loader.exec_module(module)
    return module


broker_mod = _load('api_broker')
server_mod = _load('api_server')
DecisionBroker = broker_mod.DecisionBroker
HeadlessServer = server_mod.HeadlessServer
ChatHandler = server_mod.ChatHandler

from tests.test_engine import make_engine


class TestDecisionBroker(unittest.TestCase):

    def test_permission_allow_deny_and_invalid(self):
        broker = DecisionBroker(None, timeout=5)
        results = []
        event = {'type': 'permission.request', 'request_id': 'r1',
                 'turn_id': 't1', 'name': 'bash', 'label': 'Shell',
                 'deadline': ''}
        thread = threading.Thread(
            target=lambda: results.append(broker.handle(event)))
        thread.start()
        for _ in range(100):
            if broker.pending('t1'):
                break
            time.sleep(0.01)
        self.assertEqual(len(broker.pending('t1')), 1)
        self.assertEqual(broker.pending('other'), [])
        self.assertEqual(broker.decide('missing', 'allow')[0], 404)
        self.assertEqual(broker.decide('r1', 'maybe')[0], 400)
        self.assertEqual(broker.pending('t1')[0]['name'], 'bash')
        self.assertEqual(broker.decide('r1', 'allow')[0], 200)
        thread.join(2)
        self.assertEqual(results, [{'decision': 'allow'}])
        self.assertEqual(broker.pending('t1'), [])
        self.assertEqual(broker.decide('r1', 'deny')[0], 404)

    def test_ask_answer_and_deny(self):
        broker = DecisionBroker(None, timeout=5)
        results = []
        event = {'type': 'ask.request', 'request_id': 'a1',
                 'turn_id': 't1', 'question': 'Which port?', 'context': '',
                 'options': ['80', '443'], 'origin': 'main', 'deadline': ''}
        thread = threading.Thread(
            target=lambda: results.append(broker.handle(event)))
        thread.start()
        for _ in range(100):
            if broker.pending('t1'):
                break
            time.sleep(0.01)
        self.assertEqual(broker.decide('a1', 'answer', 443)[0], 400)
        self.assertEqual(broker.decide('a1', 'allow')[0], 400)
        self.assertEqual(broker.decide('a1', 'answer', '443')[0], 200)
        thread.join(2)
        self.assertEqual(results, [{'decision': 'answer', 'answer': '443'}])

        event2 = dict(event, request_id='a2')
        thread = threading.Thread(
            target=lambda: results.append(broker.handle(event2)))
        thread.start()
        for _ in range(100):
            if broker.pending('t1'):
                break
            time.sleep(0.01)
        self.assertEqual(broker.decide('a2', 'deny')[0], 200)
        thread.join(2)
        self.assertEqual(results[-1], {'decision': 'deny', 'answer': ''})

    def test_timeout_defaults(self):
        broker = DecisionBroker(None, timeout=0.05)
        start = time.monotonic()
        result = broker.handle({'type': 'permission.request',
                                'request_id': 'p1', 'turn_id': 't1'})
        self.assertEqual(result, {'decision': 'deny'})
        self.assertGreaterEqual(time.monotonic() - start, 0.04)
        result = broker.handle({'type': 'ask.request',
                                'request_id': 'p2', 'turn_id': 't1'})
        self.assertEqual(result, {'answer': ''})

    def test_close_unblocks_waiters(self):
        broker = DecisionBroker(None, timeout=0)
        results = []
        event = {'type': 'permission.request', 'request_id': 'p1',
                 'turn_id': 't1'}
        thread = threading.Thread(
            target=lambda: results.append(broker.handle(event)))
        thread.start()
        for _ in range(100):
            if broker.pending('t1'):
                break
            time.sleep(0.01)
        broker.close()
        thread.join(2)
        self.assertEqual(results, [{'decision': 'deny'}])
        self.assertEqual(broker.pending('t1'), [])


class TestDecisionHTTP(unittest.TestCase):

    def setUp(self):
        self.engine = make_engine()
        self.broker = DecisionBroker(None, timeout=5)
        self.server = HeadlessServer(('127.0.0.1', 0), ChatHandler,
                                     engine=self.engine, broker=self.broker)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    def tearDown(self):
        self.broker.close()
        self.server.shutdown()
        self.server.server_close()
        self.engine._tmp.cleanup()

    def _post(self, path, body):
        req = Request(f'http://127.0.0.1:{self.port}{path}',
                      data=json.dumps(body).encode('utf-8'),
                      headers={'Content-Type': 'application/json'},
                      method='POST')
        with urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read())

    def _get(self, path):
        with urlopen(f'http://127.0.0.1:{self.port}{path}', timeout=10) as resp:
            return resp.status, json.loads(resp.read())

    def _wait(self, predicate, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(0.02)
        self.fail('condition not met')

    def _wait_empty(self, predicate, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            value = predicate()
            if not value:
                return value
            time.sleep(0.02)
        self.fail('condition not met')

    def _read_sse_types(self, turn_id):
        types = []
        with urlopen(
                f'http://127.0.0.1:{self.port}/turns/{turn_id}/events',
                timeout=10) as resp:
            for raw in resp:
                line = raw.decode('utf-8').strip()
                if line.startswith('data:'):
                    types.append(json.loads(line[5:].strip())['type'])
        return types

    def test_ask_over_http_round_trip(self):
        self.engine.provider.chat.side_effect = [
            [{'type': 'tool_calls', 'tool_calls': [{
                'id': 'c1', 'type': 'function',
                'function': {
                    'name': 'ask',
                    'arguments': json.dumps({
                        'question': 'Which color should the button use?',
                        'context': 'UI work',
                        'options': ['blue', 'green'],
                    }),
                }}]}],
            [{'type': 'token', 'content': 'blue it is'},
             {'type': 'done', 'reason': 'stop'}],
        ]
        status, data = self._post('/turns', {'prompt': 'make a button'})
        self.assertEqual(status, 202)
        turn_id = data['turn_id']

        def pending():
            _code, payload = self._get(f'/turns/{turn_id}/pending')
            return payload['pending']

        requests = self._wait(pending)
        request = requests[0]
        self.assertEqual(request['type'], 'ask.request')
        self.assertEqual(request['question'],
                         'Which color should the button use?')
        self.assertEqual(request['options'], ['blue', 'green'])
        self.assertEqual(request['turn_id'], turn_id)

        with self.assertRaises(HTTPError) as ctx:
            self._post(
                f"/decisions/{request['request_id']}",
                {'decision': 'bogus'})
        self.assertEqual(ctx.exception.code, 400)
        status, decided = self._post(
            f"/decisions/{request['request_id']}",
            {'decision': 'answer', 'answer': 'blue'})
        self.assertEqual(status, 200)
        self.assertEqual(decided['status'], 'decided')
        self.assertEqual(self._wait_empty(pending), [])
        with self.assertRaises(HTTPError) as ctx:
            self._post(f"/decisions/{request['request_id']}",
                       {'decision': 'answer', 'answer': 'late'})
        self.assertEqual(ctx.exception.code, 404)

        def closed():
            _code, payload = self._get(f'/turns/{turn_id}')
            return payload if payload.get('closed') else None

        final = self._wait(closed)
        self.assertEqual(final['result']['status'], 'ok')
        self.assertEqual(final['result']['content'], 'blue it is')
        types = self._read_sse_types(turn_id)
        self.assertIn('ask.request', types)
        self.assertIn('tool.start', types)
        self.assertEqual(types[-1], 'turn.end')

    def test_permission_request_over_http(self):
        self.engine.config.apply('mode', 'write')
        self.engine.provider.chat.side_effect = [
            [{'type': 'tool_calls', 'tool_calls': [{
                'id': 'c1', 'type': 'function',
                'function': {
                    'name': 'run_command',
                    'arguments': json.dumps({'command': 'echo polyglav'}),
                }}]}],
            [{'type': 'token', 'content': 'ran it'},
             {'type': 'done', 'reason': 'stop'}],
        ]
        status, data = self._post('/turns', {'prompt': 'echo hello'})
        turn_id = data['turn_id']

        def pending():
            _code, payload = self._get(f'/turns/{turn_id}/pending')
            return payload['pending']

        requests = self._wait(pending)
        request = requests[0]
        self.assertEqual(request['type'], 'permission.request')
        self.assertEqual(request['name'], 'run_command')
        self.assertTrue(request['label'])
        self.assertEqual(request['turn_id'], turn_id)
        status, decided = self._post(
            f"/decisions/{request['request_id']}", {'decision': 'allow'})
        self.assertEqual(status, 200)
        self.assertEqual(decided['decision'], 'allow')
        self.assertEqual(self._wait_empty(pending), [])

        def closed():
            _code, payload = self._get(f'/turns/{turn_id}')
            return payload if payload.get('closed') else None

        final = self._wait(closed)
        self.assertEqual(final['result']['status'], 'ok')
        self.assertEqual(final['result']['content'], 'ran it')
        types = self._read_sse_types(turn_id)
        self.assertIn('permission.request', types)
        self.assertIn('tool.end', types)
        self.assertEqual(types[-1], 'turn.end')


if __name__ == '__main__':
    unittest.main()
