import unittest

from tests.support import app, SkillTestCase, SONGS
from asknavidrome.track import Track


class LaunchTest(SkillTestCase):

    def test_launch_in_english(self):
        response = self.invoke(request_type='LaunchRequest', locale='en-GB')

        self.assertEqual(self.speech(response), '<speak>Ready!</speak>')
        self.assertEqual(response['reprompt']['outputSpeech']['ssml'], '<speak>Ready!</speak>')
        self.assertFalse(response['shouldEndSession'])

    def test_launch_in_italian(self):
        response = self.invoke(request_type='LaunchRequest', locale='it-IT')

        self.assertEqual(self.speech(response), '<speak>Eccomi! Cosa vuoi ascoltare?</speak>')


class PlayPlaylistTest(SkillTestCase):

    def test_play_playlist_in_english(self):
        response = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'rock songs'}, locale='en-US')

        self.assertEqual(self.speech(response), '<speak>Playing playlist rock songs</speak>')
        directive = self.play_directive(response)
        self.assertEqual(directive['playBehavior'], 'REPLACE_ALL')
        stream = directive['audioItem']['stream']
        self.assertEqual(stream['token'], 's1')
        self.assertTrue(stream['url'].startswith('https://music.example.test:443/rest/stream.view?'))
        self.assertIn('&id=s1', stream['url'])
        self.assertEqual(directive['audioItem']['metadata']['title'], SONGS['s1']['title'])
        self.assertTrue(response['shouldEndSession'])
        self.assertEqual(self.play_queue.get_queue_count(), 2)

    def test_play_playlist_in_italian(self):
        response = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'rock songs'}, locale='it-IT')

        self.assertEqual(self.speech(response), '<speak>Metto la playlist rock songs.</speak>')
        self.assertEqual(self.play_directive(response)['audioItem']['stream']['token'], 's1')

    def test_unknown_playlist_in_both_languages(self):
        english = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'nothing'}, locale='en-US')
        italian = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'nothing'}, locale='it-IT')

        self.assertEqual(self.speech(english), "<speak>I couldn't find the playlist nothing in the collection.</speak>")
        self.assertEqual(self.speech(italian), '<speak>Non trovo la playlist nothing nella tua raccolta.</speak>')
        self.assertNotIn('directives', english)
        self.assertNotIn('directives', italian)


class PlayArtistTest(SkillTestCase):

    def test_play_artist(self):
        response = self.invoke(intent='NaviSonicPlayMusicByArtist', slots={'artist': 'The Testers'})

        self.assertEqual(self.speech(response), '<speak>Playing music by: The Testers</speak>')
        token = self.play_directive(response)['audioItem']['stream']['token']
        self.assertIn(token, {'s1', 's2', 's3'})

    def test_artist_name_is_sanitised_in_the_request_language(self):
        english = self.invoke(intent='NaviSonicPlayMusicByArtist', slots={'artist': 'Salt & Pepper'}, locale='en-GB')
        italian = self.invoke(intent='NaviSonicPlayMusicByArtist', slots={'artist': 'Salt & Pepper'}, locale='it-IT')

        self.assertEqual(self.speech(english), '<speak>Playing music by: Salt and Pepper</speak>')
        self.assertEqual(self.speech(italian), "<speak>Ecco un po' di musica di Salt e Pepper.</speak>")
        self.assertIn(self.play_directive(italian)['audioItem']['stream']['token'], {'s4', 's5'})

    def test_unknown_artist_in_italian(self):
        response = self.invoke(intent='NaviSonicPlayMusicByArtist', slots={'artist': 'Nobody'}, locale='it-IT')

        self.assertEqual(self.speech(response), "<speak>Non trovo l'artista Nobody nella tua raccolta.</speak>")


class SongDetailsTest(SkillTestCase):

    def test_missing_tags_are_not_spoken(self):
        self.play_queue.current_track = Track(id='s9', title='Untagged', artist=None, album=None)

        english = self.invoke(intent='NaviSonicSongDetails', locale='en-US')
        italian = self.invoke(intent='NaviSonicSongDetails', locale='it-IT')

        self.assertEqual(self.speech(english), '<speak>This is Untagged by unknown, from the album unknown</speak>')
        self.assertEqual(self.speech(italian), "<speak>Questo è Untagged di sconosciuto, dall'album sconosciuto.</speak>")


    def test_empty_tags_are_unknown(self):
        self.play_queue.current_track = Track()

        response = self.invoke(intent='NaviSonicSongDetails', locale='en-US')

        self.assertEqual(self.speech(response), '<speak>This is unknown by unknown, from the album unknown</speak>')


class SanitiseTest(unittest.TestCase):

    def test_separators_become_words(self):
        self.assertEqual(app.sanitise_speech_output('AC/DC'), 'AC and DC')
        self.assertEqual(app.sanitise_speech_output('Salt&Pepper', 'e'), 'Salt e Pepper')
        self.assertEqual(app.sanitise_speech_output('Simon & Garfunkel'), 'Simon and Garfunkel')
        self.assertEqual(app.sanitise_speech_output('"Rock\'n\'roll" <live>'), "Rock'n'roll live")


class PlayAlbumTest(SkillTestCase):

    def test_play_album_in_italian(self):
        response = self.invoke(intent='NaviSonicPlayAlbumByArtist', slots={'album': 'seasoning'}, locale='it-IT')

        self.assertEqual(self.speech(response), "<speak>Ecco l'album seasoning.</speak>")
        self.assertEqual(self.play_directive(response)['audioItem']['stream']['token'], 's4')

    def test_apostrophes_in_names_are_kept(self):
        response = self.invoke(intent='NaviSonicPlayAlbumByArtist', slots={'album': "L'amore"}, locale='it-IT')

        self.assertEqual(self.speech(response), "<speak>Non trovo l'album L'amore nella tua raccolta.</speak>")


class PlaybackControlTest(SkillTestCase):

    def test_next_plays_the_following_track(self):
        self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'Rock Songs'})

        response = self.invoke(intent='AMAZON.NextIntent')

        directive = self.play_directive(response)
        self.assertEqual(directive['playBehavior'], 'REPLACE_ALL')
        self.assertEqual(directive['audioItem']['stream']['token'], 's4')
        self.assertEqual(directive['audioItem']['stream']['offsetInMilliseconds'], 0)
        self.assertNotIn('outputSpeech', response)

    def test_pause_stops_playback(self):
        self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'Rock Songs'})

        response = self.invoke(intent='AMAZON.PauseIntent')

        self.assertEqual([d['type'] for d in response['directives']], ['AudioPlayer.Stop'])
        self.assertNotIn('outputSpeech', response)


class FallbackTest(SkillTestCase):

    def test_unknown_intent_in_english(self):
        response = self.invoke(intent='NaviSonicNoSuchIntent', locale='en-US')

        self.assertEqual(self.speech(response), "<speak>Sorry, I didn't get that. Can you please say it again!!</speak>")
        self.assertFalse(response['shouldEndSession'])

    def test_fallback_intent_in_italian(self):
        response = self.invoke(intent='AMAZON.FallbackIntent', locale='it-IT')

        self.assertEqual(self.speech(response), '<speak>Scusa, non ho capito. Puoi ripetere?</speak>')


class DeviceWithoutAudioPlayerTest(SkillTestCase):
    """Requests from devices that do not list the AudioPlayer interface"""

    def test_intent_gets_a_clear_reply(self):
        response = self.invoke(intent='NaviSonicPlayMusicRandom', audio_player=False)

        self.assertEqual(self.speech(response), '<speak>This device is not supported</speak>')
        self.assertTrue(response['shouldEndSession'])
        self.assertNotIn('directives', response)

    def test_session_end_gets_no_speech(self):
        response = self.invoke(request_type='SessionEndedRequest', audio_player=False)

        self.assertNotIn('outputSpeech', response)

    def test_reply_follows_the_locale(self):
        response = self.invoke(intent='AMAZON.HelpIntent', audio_player=False, locale='it-IT')

        self.assertEqual(self.speech(response),
                         '<speak>Questo dispositivo non può riprodurre musica con questa skill.</speak>')


if __name__ == '__main__':
    unittest.main()
