import logging
import unittest
from unittest import mock

import requests
from flask import Flask
from requests.structures import CaseInsensitiveDict

from tests.support import make_connection
from asknavidrome import stream_proxy
from asknavidrome.stream_proxy import StreamLinks, safe_range

SECRET = b'0123456789abcdef0123456789abcdef'
NOW = 1_800_000_000
AUDIO = b'ID3' + bytes(range(256)) * 4


class FakeRaw:

    def __init__(self, body):
        self.body = body

    def stream(self, chunk_size, decode_content=True):
        for start in range(0, len(self.body), chunk_size):
            yield self.body[start:start + chunk_size]


class FakeUpstream:
    """Stands in for the media server's reply to stream.view"""

    def __init__(self, status=200, headers=None, body=AUDIO):
        self.status_code = status
        self.headers = CaseInsensitiveDict(headers if headers is not None else {
            'Content-Type': 'audio/mpeg', 'Content-Length': str(len(body)), 'Accept-Ranges': 'bytes'})
        self.raw = FakeRaw(body)
        self.closed = False

    def close(self):
        self.closed = True


def make_links(now=NOW):
    return StreamLinks('https://skill.example.test/alexa', SECRET, clock=lambda: now)


def split(url):
    path, query = url.split('?')
    params = dict(part.split('=') for part in query.split('&'))
    return path.split('/')[-1], params['exp'], params['sig']


class StreamLinksTest(unittest.TestCase):

    def test_link_format_and_lifetime(self):
        url = make_links().url_for('a1B2-c_3')

        self.assertRegex(url, r'^https://skill\.example\.test/alexa/stream/a1B2-c_3\?exp=\d+&sig=[0-9a-f]{64}$')
        track_id, expires, signature = split(url)
        self.assertEqual(int(expires), NOW + stream_proxy.LINK_LIFETIME)
        self.assertTrue(make_links().is_valid(track_id, expires, signature))

    def test_hostile_track_ids_are_not_signed(self):
        for track_id in ('', '../rest/getUser', 'a/b', 'a b', 's1?x=1', 'a\0b', 'é', 'x' * 101, None, 7):
            with self.subTest(track_id=track_id):
                with self.assertRaises(ValueError):
                    make_links().url_for(track_id)

    def test_rejects_bad_links(self):
        track_id, expires, signature = split(make_links().url_for('s1'))
        other_key = StreamLinks('https://skill.example.test', b'x' * 32, clock=lambda: NOW)
        _, _, foreign = split(other_key.url_for('s1'))

        cases = {
            'tampered id': ('s2', expires, signature),
            'tampered expiry': (track_id, str(int(expires) + 1), signature),
            'other secret': (track_id, expires, foreign),
            'flipped signature': (track_id, expires, signature[:-1] + ('0' if signature[-1] != '0' else '1')),
            'upper case signature': (track_id, expires, signature.upper()),
            'short signature': (track_id, expires, signature[:-2]),
            'empty signature': (track_id, expires, ''),
            'empty expiry': (track_id, '', signature),
            'negative expiry': (track_id, '-1', signature),
            'huge expiry': (track_id, '9' * 40, signature),
            'traversal id': ('../s1', expires, signature),
        }
        for name, args in cases.items():
            with self.subTest(name):
                self.assertFalse(make_links().is_valid(*args))

    def test_expired_link(self):
        track_id, expires, signature = split(make_links().url_for('s1'))

        self.assertTrue(make_links(now=int(expires)).is_valid(track_id, expires, signature))
        self.assertFalse(make_links(now=int(expires) + 1).is_valid(track_id, expires, signature))

    def test_secret_not_in_repr(self):
        self.assertNotIn(SECRET.decode(), repr(make_links()))


class SafeRangeTest(unittest.TestCase):

    def test_single_ranges_pass(self):
        self.assertEqual(safe_range('bytes=0-'), 'bytes=0-')
        self.assertEqual(safe_range('bytes=100-199'), 'bytes=100-199')
        self.assertEqual(safe_range(' bytes=007-8 '), 'bytes=7-8')
        self.assertEqual(safe_range('bytes=-500'), 'bytes=-500')

    def test_other_ranges_are_ignored(self):
        for value in (None, '', 'bytes=', 'bytes=-', 'bytes=5-1', 'bytes=0-1,5-9', 'items=0-1', 'bytes=a-b',
                      'bytes=0-1\r\nX-Injected: 1', 'bytes = 1-2', 'bytes=' + '9' * 16 + '-',
                      'bytes=0-' + ' ' * 100, 'x' * 10000):
            with self.subTest(value=value):
                self.assertIsNone(safe_range(value))


class StreamRouteTest(unittest.TestCase):

    def setUp(self):
        self.links = make_links()
        self.upstream = FakeUpstream()
        self.open_stream = mock.Mock(return_value=self.upstream)
        flask_app = Flask(__name__)
        stream_proxy.register_stream_route(flask_app, self.links, self.open_stream)
        self.client = flask_app.test_client()

    def get(self, url, **kwargs):
        kwargs.setdefault('buffered', True)
        return self.client.get(url.replace('https://skill.example.test/alexa', ''), **kwargs)

    def test_streams_the_track(self):
        response = self.get(self.links.url_for('s1'), buffered=False)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, AUDIO)
        self.assertEqual(response.headers['Content-Type'], 'audio/mpeg')
        self.assertEqual(response.headers['Content-Length'], str(len(AUDIO)))
        self.assertEqual(response.headers['Accept-Ranges'], 'bytes')
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.open_stream.assert_called_once_with('s1', None)
        self.assertFalse(self.upstream.closed)
        response.close()
        self.assertTrue(self.upstream.closed)

    def test_range_is_passed_through(self):
        self.upstream.status_code = 206
        self.upstream.headers = CaseInsensitiveDict({
            'Content-Type': 'audio/flac', 'Content-Length': '10', 'Content-Range': f'bytes 10-19/{len(AUDIO)}',
            'Accept-Ranges': 'bytes', 'Set-Cookie': 'nd=1', 'X-Internal': 'yes'})
        self.upstream.raw = FakeRaw(AUDIO[10:20])

        response = self.get(self.links.url_for('s1'), headers={'Range': 'bytes=10-19'})

        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.data, AUDIO[10:20])
        self.assertEqual(response.headers['Content-Range'], f'bytes 10-19/{len(AUDIO)}')
        self.assertEqual(response.headers['Content-Length'], '10')
        self.assertNotIn('Set-Cookie', response.headers)
        self.assertNotIn('X-Internal', response.headers)
        self.open_stream.assert_called_once_with('s1', 'bytes=10-19')

    def test_bad_range_is_not_forwarded(self):
        for value in ('bytes=0-1,4-5', 'bytes=' + '1' * 5000 + '-', 'bytes=9-2'):
            with self.subTest(value=value):
                self.open_stream.reset_mock()
                response = self.get(self.links.url_for('s1'), headers={'Range': value})

                self.assertEqual(response.status_code, 200)
                self.open_stream.assert_called_once_with('s1', None)

    def test_unsatisfiable_range(self):
        self.upstream.status_code = 416
        self.upstream.headers = CaseInsensitiveDict({'Content-Range': f'bytes */{len(AUDIO)}',
                                                     'Content-Type': 'text/plain', 'Content-Length': '20'})

        response = self.get(self.links.url_for('s1'), headers={'Range': 'bytes=99999-'})

        self.assertEqual(response.status_code, 416)
        self.assertEqual(response.headers['Content-Range'], f'bytes */{len(AUDIO)}')
        self.assertEqual(response.data, b'')
        self.assertTrue(self.upstream.closed)

    def test_bad_links_are_refused(self):
        url = self.links.url_for('s1')
        track_id, expires, signature = split(url)
        expired = StreamLinks('https://skill.example.test/alexa', SECRET,
                              clock=lambda: NOW - stream_proxy.LINK_LIFETIME - 10).url_for('s1')

        for path in (f'/stream/s2?exp={expires}&sig={signature}',
                     f'/stream/s1?exp={expires}',
                     f'/stream/s1?sig={signature}',
                     f'/stream/s1?exp={expires}&sig={"0" * 64}',
                     f'/stream/..%2Frest%2FgetUser?exp={expires}&sig={signature}',
                     f'/stream/%2E%2E?exp={expires}&sig={signature}',
                     f'/stream/s1%00?exp={expires}&sig={signature}',
                     expired.replace('https://skill.example.test/alexa', '')):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertIn(response.status_code, (403, 404))

        self.open_stream.assert_not_called()

    def test_concurrent_streams_are_limited(self):
        flask_app = Flask(__name__)
        stream_proxy.register_stream_route(flask_app, self.links, lambda track_id, byte_range: FakeUpstream(),
                                           max_streams=2)
        client = flask_app.test_client()
        url = self.links.url_for('s1').replace('https://skill.example.test/alexa', '')

        first = client.get(url)
        second = client.get(url)
        refused = client.get(url, buffered=True)
        self.assertEqual((first.status_code, second.status_code, refused.status_code), (200, 200, 503))
        self.assertEqual(refused.headers['Retry-After'], '5')
        self.assertEqual(refused.headers['Cache-Control'], 'no-store')

        first.close()
        self.assertEqual(client.get(url, buffered=True).status_code, 200)
        third = client.get(url)
        self.assertEqual(third.status_code, 200)
        self.assertEqual(client.get(url, buffered=True).status_code, 503)
        second.close()
        third.close()

    def test_failed_streams_free_their_slot(self):
        flask_app = Flask(__name__)
        failing = mock.Mock(side_effect=requests.ConnectionError('down'))
        stream_proxy.register_stream_route(flask_app, self.links, failing, max_streams=1)
        client = flask_app.test_client()
        url = self.links.url_for('s1').replace('https://skill.example.test/alexa', '')

        for _ in range(3):
            self.assertEqual(client.get(url, buffered=True).status_code, 502)

        failing.side_effect = None
        failing.return_value = FakeUpstream(200, {'Content-Type': 'text/xml'}, b'<error/>')
        for _ in range(3):
            self.assertEqual(client.get(url, buffered=True).status_code, 502)

        self.assertEqual(client.get('/stream/s1?exp=1&sig=' + '0' * 64, buffered=True).status_code, 403)
        failing.return_value = FakeUpstream()
        self.assertEqual(client.get(url, buffered=True).status_code, 200)

    def test_only_get_and_head(self):
        url = self.links.url_for('s1').replace('https://skill.example.test/alexa', '')

        self.assertEqual(self.client.post(url).status_code, 405)
        head = self.client.head(url, buffered=False)
        self.assertEqual(head.status_code, 200)
        self.assertEqual(head.data, b'')
        head.close()
        self.assertTrue(self.upstream.closed)

    def test_media_server_errors_become_bad_gateway(self):
        cases = {
            'subsonic error as xml': FakeUpstream(200, {'Content-Type': 'text/xml'}, b'<subsonic-response status="failed"/>'),
            'subsonic error as json': FakeUpstream(200, {'Content-Type': 'application/json'}, b'{}'),
            'not found': FakeUpstream(404, {'Content-Type': 'text/plain'}, b'not found'),
            'server error': FakeUpstream(500, {'Content-Type': 'audio/mpeg'}, b''),
            'redirect': FakeUpstream(302, {'Location': 'https://elsewhere.example.test/x'}, b''),
            'no content type': FakeUpstream(200, {}, AUDIO),
        }
        for name, upstream in cases.items():
            with self.subTest(name):
                self.open_stream.return_value = upstream
                response = self.get(self.links.url_for('s1'))

                self.assertEqual(response.status_code, 502)
                self.assertNotIn(b'subsonic', response.data)
                self.assertNotIn('Location', response.headers)
                self.assertTrue(upstream.closed)

    def test_unreachable_media_server(self):
        self.open_stream.side_effect = requests.ConnectTimeout('timed out')

        response = self.get(self.links.url_for('s1'))

        self.assertEqual(response.status_code, 502)

    def test_secrets_never_reach_the_logs(self):
        token_url = 'https://music.example.test:443/rest/stream.view?u=listener&t=deadbeefcafe&s=salt123&id=s1'
        url = self.links.url_for('s1')
        _, expires, signature = split(url)

        with self.assertLogs(level=logging.DEBUG) as logs:
            self.get(url)
            self.client.get(f'/stream/s1?exp={expires}&sig={"1" * 64}')
            self.open_stream.side_effect = requests.ConnectionError(f'Max retries exceeded with url: {token_url}')
            self.get(url)
            self.open_stream.side_effect = None
            self.open_stream.return_value = FakeUpstream(200, {'Content-Type': 'text/xml'}, b'<error/>')
            self.get(url)
            logging.getLogger('asknavidrome').debug('marker')

        output = '\n'.join(logs.output)
        for secret in (SECRET.decode(), signature, 'deadbeefcafe', 'salt123', token_url):
            self.assertNotIn(secret, output)
        self.assertIn('ConnectionError', output)


class OpenStreamTest(unittest.TestCase):

    def test_request_to_the_media_server(self):
        connection = make_connection()

        with mock.patch.object(stream_proxy.requests, 'get') as get:
            connection.open_stream('s1', 'bytes=0-')

        (url,), kwargs = get.call_args
        self.assertEqual(url, 'https://music.example.test:443/rest/stream.view')
        self.assertFalse(kwargs['allow_redirects'])
        self.assertTrue(kwargs['stream'])
        self.assertEqual(kwargs['timeout'], (5, 30))
        self.assertEqual(kwargs['headers'], {'Accept-Encoding': 'identity', 'Range': 'bytes=0-'})
        params = kwargs['params']
        self.assertEqual((params['u'], params['id'], params['v']), ('listener', 's1', '1.16.1'))
        self.assertRegex(params['t'], r'^[0-9a-f]{32}$')
        self.assertNotIn('p', params)
        self.assertNotIn('secret', params.values())

    def test_no_range_header_without_range(self):
        connection = make_connection()

        with mock.patch.object(stream_proxy.requests, 'get') as get:
            connection.open_stream('s1')

        self.assertNotIn('Range', get.call_args.kwargs['headers'])


if __name__ == '__main__':
    unittest.main()
