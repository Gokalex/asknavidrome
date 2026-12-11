import io
import json
import logging
import os
import unittest
from unittest import mock

from ask_sdk_core.exceptions import AskSdkException
from ask_sdk_core.serialize import DefaultSerializer
from ask_sdk_model import RequestEnvelope
from flask_ask_sdk.skill_adapter import VERIFY_SIGNATURE_APP_CONFIG, VERIFY_TIMESTAMP_APP_CONFIG

from tests.support import app, envelope, make_connection, MediaQueue, SKILL_ID

ENVIRONMENT = {
    'NAVI_SKILL_ID': 'amzn1.ask.skill.test',
    'NAVI_SONG_COUNT': '50',
    'NAVI_URL': 'https://music.example.test',
    'NAVI_USER': 'listener',
    'NAVI_PASS': 'secret',
    'NAVI_PORT': '443',
    'NAVI_API_PATH': '/rest',
    'NAVI_API_VER': '1.16.1',
}

PUBLIC = {
    'NAVI_PUBLIC_URL': 'https://skill.example.test/alexa/',
    'NAVI_STREAM_SECRET': 'k' * 40,
}


class ConfigTest(unittest.TestCase):

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.addCleanup(app.logger.setLevel, app.logger.level)

    def test_reads_every_required_setting(self):
        self.assertEqual(app.load_config(ENVIRONMENT),
                         dict(ENVIRONMENT, NAVI_SONG_COUNT=50, NAVI_PORT=443))

    def test_missing_setting_raises(self):
        for name in ENVIRONMENT:
            with self.subTest(name=name):
                environ = {key: value for key, value in ENVIRONMENT.items() if key != name}
                with self.assertRaises(NameError):
                    app.load_config(environ)

    def test_numeric_settings_are_checked(self):
        bad_values = {
            'NAVI_SONG_COUNT': ['', 'fifty', '0', '-5', '2.5', '1e3', '10001', '٣'],
            'NAVI_PORT': ['', 'https', '0', '65536', '-1', '443/tcp'],
        }
        for name, values in bad_values.items():
            for value in values:
                with self.subTest(name=name, value=value):
                    with self.assertRaisesRegex(ValueError, name):
                        app.load_config(dict(ENVIRONMENT, **{name: value}))

        config = app.load_config(dict(ENVIRONMENT, NAVI_SONG_COUNT=' 1 ', NAVI_PORT='65535'))
        self.assertEqual((config['NAVI_SONG_COUNT'], config['NAVI_PORT']), (1, 65535))

    def test_log_level(self):
        self.assertEqual(app.set_log_level({}), 0)
        self.assertEqual(app.set_log_level({'NAVI_DEBUG': '1'}), 1)
        self.assertEqual(app.set_log_level({'NAVI_DEBUG': '3'}), 3)
        self.assertEqual(app.set_log_level({'NAVI_DEBUG': '7'}), 0)
        self.assertEqual(app.set_log_level({'NAVI_DEBUG': 'true'}), 0)
        self.assertEqual(app.set_log_level({'NAVI_DEBUG': ''}), 0)


class RedactCredentialsTest(unittest.TestCase):

    def format(self, message, *args):
        stream = io.StringIO()
        log_handler = logging.StreamHandler(stream)
        log_handler.addFilter(app.RedactCredentials())
        test_logger = logging.getLogger('tests.redact')
        test_logger.addHandler(log_handler)
        test_logger.propagate = False
        self.addCleanup(test_logger.removeHandler, log_handler)
        test_logger.warning(message, *args)
        return stream.getvalue()

    def test_access_log_signature_is_hidden(self):
        sig = 'ab' * 32
        output = self.format('%s - - [%s] "%s" %s -', '10.0.0.1', 'now',
                             f'GET /stream/s1?exp=1700000000&sig={sig} HTTP/1.1', '200')

        self.assertNotIn(sig, output)
        self.assertIn('/stream/s1?exp=1700000000&sig=[redacted] HTTP/1.1', output)

    def test_subsonic_token_is_hidden(self):
        output = self.format('"GET /rest/stream.view?u=listener&t=0123456789abcdef&s=salty&p=enc:7365637265&id=s1 '
                             'HTTP/1.1" 200 None')

        for value in ('0123456789abcdef', 'salty', '7365637265'):
            self.assertNotIn(value, output)
        self.assertIn('u=listener', output)
        self.assertIn('id=s1', output)

    def test_broken_log_calls_do_not_raise(self):
        record = logging.LogRecord('tests', logging.WARNING, __file__, 1, 'one %s',
                                   ('https://nav.example.test/rest/stream.view?u=x&t=deadbeef&s=salt', 'b'), None)

        self.assertTrue(app.RedactCredentials().filter(record))
        self.assertNotIn('deadbeef', record.getMessage())
        self.assertIn('t=[redacted]', record.getMessage())

    def test_other_messages_are_untouched(self):
        self.assertEqual(self.format('Playing %s by %s', 'Song', 'Artist'), 'Playing Song by Artist\n')


class FakeManager:

    @classmethod
    def register(cls, name, callable):
        pass

    def start(self):
        pass

    def MediaQueue(self):
        return MediaQueue()


class CreateAppTest(unittest.TestCase):

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.addCleanup(app.logger.setLevel, app.logger.level)

        for patcher in (
            mock.patch.multiple(app, connection=None, play_queue=None, manager=None, min_song_count=None,
                                navidrome_log_level=0, BaseManager=FakeManager),
            mock.patch.object(app.api, 'SubsonicConnection', side_effect=self.fake_connection),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def fake_connection(*args):
        connection = make_connection()
        connection.stream_links = args[6]
        return connection

    def create_app(self, debug, **extra):
        with mock.patch.dict(os.environ, dict(ENVIRONMENT, NAVI_DEBUG=debug, **extra), clear=True):
            return app.create_app()

    def rules(self, flask_app):
        return {rule.rule for rule in flask_app.url_map.iter_rules() if rule.endpoint != 'static'}

    def test_serves_the_skill(self):
        flask_app = self.create_app('1')

        self.assertEqual(self.rules(flask_app), {'/'})
        self.assertEqual(app.min_song_count, 50)
        self.assertIsInstance(app.play_queue, MediaQueue)
        app.api.SubsonicConnection.assert_called_once_with('https://music.example.test', 'listener', 'secret',
                                                           443, '/rest', '1.16.1', None)
        self.assertIsNone(app.connection.stream_links)

    def test_debug_pages_only_at_level_3(self):
        flask_app = self.create_app('3')

        self.assertEqual(self.rules(flask_app), {'/', '/queue', '/history', '/buffer'})
        self.assertEqual(flask_app.test_client().get('/queue').status_code, 200)

    def test_public_url_adds_only_the_stream_route(self):
        for debug in ('0', '1', '2', '3'):
            with self.subTest(debug=debug):
                flask_app = self.create_app(debug, **PUBLIC)

                self.assertEqual(self.rules(flask_app), {'/', '/stream/<track_id>'})
                for path in ('/queue', '/history', '/buffer', '/static/x', '/stream/', '/stream/s1/x'):
                    self.assertEqual(flask_app.test_client().get(path).status_code, 404, path)

        self.assertEqual(app.connection.stream_links.public_url, 'https://skill.example.test/alexa')

    def test_debug_pages_with_public_url_need_explicit_opt_in(self):
        flask_app = self.create_app('3', NAVI_DEBUG_PAGES='true', **PUBLIC)

        self.assertEqual(self.rules(flask_app), {'/', '/stream/<track_id>', '/queue', '/history', '/buffer'})

    def test_invalid_public_url_stops_start_up(self):
        for url in ('http://skill.example.test', 'skill.example.test', 'https://', 'https://user:pw@skill.example.test',
                    'https://@skill.example.test', 'https://skill.example.test/?a=1', 'https://skill.example.test/?',
                    'https://skill.example.test/#', 'https://skill.example.test:8443', 'https://skill.example.test:x',
                    'https://skill.example.test:99999', 'ftp://skill.example.test'):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    self.create_app('0', NAVI_PUBLIC_URL=url)

    def test_public_url_on_port_443(self):
        self.create_app('0', NAVI_PUBLIC_URL='https://skill.example.test:443/alexa', NAVI_STREAM_SECRET='k' * 32)

        self.assertTrue(app.connection.stream_links.url_for('s1').startswith('https://skill.example.test:443/alexa/stream/s1?'))

    def test_short_stream_secret_stops_start_up(self):
        with self.assertRaisesRegex(ValueError, 'NAVI_STREAM_SECRET'):
            self.create_app('0', NAVI_PUBLIC_URL='https://skill.example.test', NAVI_STREAM_SECRET='short')

    def test_missing_stream_secret_is_generated_with_a_warning(self):
        logging.disable(logging.NOTSET)
        with self.assertLogs('asknavidrome.stream_proxy', level='WARNING') as logs:
            self.create_app('0', NAVI_PUBLIC_URL='https://skill.example.test')

        self.assertIn('NAVI_STREAM_SECRET is not set', '\n'.join(logs.output))
        links = app.connection.stream_links
        url = links.url_for('s1')
        self.assertTrue(url.startswith('https://skill.example.test/stream/s1?exp='))

    def test_alexa_request_verification_is_on(self):
        flask_app = self.create_app('0', **PUBLIC)

        self.assertTrue(flask_app.config[VERIFY_SIGNATURE_APP_CONFIG])
        self.assertTrue(flask_app.config[VERIFY_TIMESTAMP_APP_CONFIG])

        # An unsigned request is refused before any handler runs
        response = flask_app.test_client().post('/', data=json.dumps(envelope(request_type='LaunchRequest')),
                                                content_type='application/json')
        self.assertEqual(response.status_code, 400)

    def test_bodies_that_are_not_alexa_requests_get_400(self):
        flask_app = self.create_app('0', **PUBLIC)
        client = flask_app.test_client()
        bodies = {
            'form': ('playlist=rock&x=1', 'application/x-www-form-urlencoded'),
            'multipart form': ({'playlist': 'rock'}, 'multipart/form-data'),
            'empty': ('', 'application/json'),
            'not json': ('{"version": ', 'application/json'),
            'not utf-8': (b'\xff\xfe{}', 'application/json'),
            'json list': ('[1, 2]', 'application/json'),
            'deep nesting': ('[' * 100_000 + ']' * 100_000, 'application/json'),
            'bad request type': (json.dumps({'request': {'type': 'NoSuchRequest'}}), 'application/json'),
            'null': ('null', 'application/json'),
            'no request': ('{"version": "1.0"}', 'application/json'),
        }

        with mock.patch.object(app.CustomSkill, 'invoke') as invoke:
            for name, (body, content_type) in bodies.items():
                with self.subTest(name):
                    response = client.post('/', data=body, content_type=content_type)

                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')

        invoke.assert_not_called()

    def test_large_bodies_are_refused(self):
        flask_app = self.create_app('0', **PUBLIC)

        response = flask_app.test_client().post('/', data='{"a": "' + 'x' * app.MAX_REQUEST_BYTES + '"}',
                                                content_type='application/json')

        self.assertEqual(response.status_code, 413)

    def test_requests_for_another_skill_are_refused(self):
        skill = app.build_skill(SKILL_ID)
        other = envelope(request_type='LaunchRequest')
        other['context']['System']['application']['applicationId'] = 'amzn1.ask.skill.someone-else'
        other['session']['application']['applicationId'] = 'amzn1.ask.skill.someone-else'
        request = DefaultSerializer().deserialize(json.dumps(other), RequestEnvelope)

        with self.assertRaisesRegex(AskSdkException, 'Skill ID Verification failed'):
            skill.invoke(request_envelope=request, context=None)

    def test_main_serves_requests_in_threads(self):
        flask_app = mock.Mock()
        with mock.patch.object(app, 'create_app', return_value=flask_app):
            app.main()

        flask_app.run.assert_called_once_with(host='0.0.0.0', threaded=True, request_handler=app.RequestHandler)
        self.assertEqual(app.RequestHandler.timeout, 120)

    def test_security_headers_on_every_response(self):
        flask_app = self.create_app('3', NAVI_DEBUG_PAGES='true', **PUBLIC)
        client = flask_app.test_client()

        for response in (client.get('/queue'), client.get('/nothing'), client.get('/'), client.post('/', data='{}'),
                         client.get('/stream/s1?exp=1&sig=' + '0' * 64)):
            with self.subTest(status=response.status_code):
                self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
                self.assertEqual(response.headers['X-Frame-Options'], 'DENY')
                self.assertEqual(response.headers['Content-Security-Policy'], "frame-ancestors 'none'")
                self.assertEqual(response.headers['Referrer-Policy'], 'no-referrer')


if __name__ == '__main__':
    unittest.main()
