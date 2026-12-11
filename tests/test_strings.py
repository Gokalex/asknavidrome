import string
import unittest

from tests import support  # noqa: F401
from asknavidrome import strings


def placeholders(text):
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


class StringsTest(unittest.TestCase):

    def test_language_for_locale(self):
        self.assertEqual(strings.language_for('it-IT'), 'it')
        self.assertEqual(strings.language_for('it-CH'), 'it')
        self.assertEqual(strings.language_for('en-US'), 'en')
        self.assertEqual(strings.language_for('en-GB'), 'en')
        self.assertEqual(strings.language_for('de-DE'), 'en')
        self.assertEqual(strings.language_for(None), 'en')

    def test_every_language_has_the_same_replies_and_placeholders(self):
        english = strings.STRINGS['en']

        for language, table in strings.STRINGS.items():
            with self.subTest(language=language):
                self.assertEqual(set(table), set(english))
                for key, text in table.items():
                    self.assertEqual(placeholders(text), placeholders(english[key]), key)

    def test_templates_are_safe_in_ssml(self):
        for language, table in strings.STRINGS.items():
            for key, text in table.items():
                with self.subTest(language=language, key=key):
                    self.assertFalse(set(text) & set('&<>"\\/'), text)


if __name__ == '__main__':
    unittest.main()
