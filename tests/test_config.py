import logging
import os
import unittest
from unittest import mock

from tests.support import app, make_connection, MediaQueue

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


class ConfigTest(unittest.TestCase):

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.addCleanup(app.logger.setLevel, app.logger.level)

    def test_reads_every_required_setting(self):
        self.assertEqual(app.load_config(ENVIRONMENT), ENVIRONMENT)

    def test_missing_setting_raises(self):
        for name in ENVIRONMENT:
            with self.subTest(name=name):
                environ = {key: value for key, value in ENVIRONMENT.items() if key != name}
                with self.assertRaises(NameError):
                    app.load_config(environ)

    def test_log_level(self):
        self.assertEqual(app.set_log_level({}), 0)
        self.assertEqual(app.set_log_level({'NAVI_DEBUG': '1'}), 1)
        self.assertEqual(app.set_log_level({'NAVI_DEBUG': '3'}), 3)
        self.assertEqual(app.set_log_level({'NAVI_DEBUG': '7'}), 0)
        self.assertEqual(app.set_log_level({'NAVI_DEBUG': 'true'}), 0)
        self.assertEqual(app.set_log_level({'NAVI_DEBUG': ''}), 0)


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
            mock.patch.object(app.api, 'SubsonicConnection', side_effect=lambda *args: make_connection()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def create_app(self, debug):
        with mock.patch.dict(os.environ, dict(ENVIRONMENT, NAVI_DEBUG=debug), clear=True):
            return app.create_app()

    def rules(self, flask_app):
        return {rule.rule for rule in flask_app.url_map.iter_rules() if rule.endpoint != 'static'}

    def test_serves_the_skill(self):
        flask_app = self.create_app('1')

        self.assertEqual(self.rules(flask_app), {'/'})
        self.assertEqual(app.min_song_count, '50')
        self.assertIsInstance(app.play_queue, MediaQueue)
        app.api.SubsonicConnection.assert_called_once_with('https://music.example.test', 'listener', 'secret',
                                                           '443', '/rest', '1.16.1')

    def test_debug_pages_only_at_level_3(self):
        flask_app = self.create_app('3')

        self.assertEqual(self.rules(flask_app), {'/', '/queue', '/history', '/buffer'})
        self.assertEqual(flask_app.test_client().get('/queue').status_code, 200)


if __name__ == '__main__':
    unittest.main()
