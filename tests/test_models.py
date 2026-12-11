import glob
import json
import os
import re
import unittest

from tests.support import ROOT

MODELS_DIR = os.path.join(ROOT, 'models')
REFERENCE_LOCALE = 'en-GB'

# Letters of any script, spaces, apostrophes, hyphens, periods after a single letter (a. p. i.) and {slot}
# references: the console rejects digits and other punctuation.
SAMPLE_PATTERN = re.compile(r"^(?:[^\W\d_]|[ '\-]|(?<=[^\W\d_])(?<![^\W\d_]{2})\.|\{[A-Za-z_]+\})+$")
SLOT_PATTERN = re.compile(r'\{([^}]*)\}')


def load_models():
    models = {}
    for path in sorted(glob.glob(os.path.join(MODELS_DIR, '*.json'))):
        with open(path, encoding='utf-8') as model_file:
            models[os.path.basename(path)[:-len('.json')]] = json.load(model_file)['interactionModel']['languageModel']
    return models


def intent_signature(language_model):
    """Intent names with their slot names and types, which must match in every locale"""

    return {intent['name']: sorted((slot['name'], slot['type']) for slot in intent.get('slots', []))
            for intent in language_model['intents']}


class InteractionModelTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.models = load_models()

    def test_expected_locales_exist(self):
        self.assertLessEqual({'en-GB', 'en-US', 'it-IT'}, set(self.models))

    def test_locales_share_the_same_intents_and_slots(self):
        reference = intent_signature(self.models[REFERENCE_LOCALE])

        for locale, model in self.models.items():
            with self.subTest(locale=locale):
                self.assertEqual(intent_signature(model), reference)

    def test_invocation_name(self):
        for locale, model in self.models.items():
            with self.subTest(locale=locale):
                name = model['invocationName']
                self.assertRegex(name, r'^[^\W\d_][^\W\d_ .\-]*(?: [^\W\d_ .\-]+)*$')
                self.assertEqual(name, name.lower())

    def test_samples(self):
        for locale, model in self.models.items():
            custom_types = {slot_type['name'] for slot_type in model.get('types', [])}
            seen = {}

            for intent in model['intents']:
                slots = {slot['name']: slot['type'] for slot in intent.get('slots', [])}

                if not intent['name'].startswith('AMAZON.'):
                    with self.subTest(locale=locale, intent=intent['name']):
                        self.assertTrue(intent['samples'], 'custom intents need sample utterances')

                for slot_name, slot_type in slots.items():
                    with self.subTest(locale=locale, intent=intent['name'], slot=slot_name):
                        self.assertTrue(slot_type.startswith('AMAZON.') or slot_type in custom_types, slot_type)

                for sample in intent['samples']:
                    with self.subTest(locale=locale, intent=intent['name'], sample=sample):
                        self.assertRegex(sample, SAMPLE_PATTERN)
                        self.assertLessEqual(set(SLOT_PATTERN.findall(sample)), set(slots))
                        key = sample.lower()
                        self.assertNotIn(key, seen, f'also used by {seen.get(key)}')
                        seen[key] = intent['name']

    def test_custom_slot_types_have_values(self):
        for locale, model in self.models.items():
            for slot_type in model.get('types', []):
                with self.subTest(locale=locale, type=slot_type['name']):
                    self.assertTrue(slot_type['values'])


if __name__ == '__main__':
    unittest.main()
