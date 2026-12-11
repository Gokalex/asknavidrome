import unittest
from unittest import mock

from tests import support
from tests.support import app, SkillTestCase, SONGS, _song
from asknavidrome.media_queue import MediaQueue
from asknavidrome.stream_proxy import StreamLinks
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

        # The reply names the playlist as Navidrome spells it
        self.assertEqual(self.speech(response), '<speak>Playing playlist Rock Songs</speak>')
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

        self.assertEqual(self.speech(response), '<speak>Metto la playlist Rock Songs.</speak>')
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


class ShortListTest(SkillTestCase):
    """Every way of building a queue works with one track or none"""

    def one_song(self):
        conn = self.connection.conn
        conn.getPlaylist = lambda playlist_id: {'playlist': {'entry': [{'id': 's1'}]}}
        conn.getStarred2 = lambda: {'starred2': {'song': [_song('s3')]}}
        conn.getSongsByGenre = lambda genre, count: {'songsByGenre': {'song': [_song('s2')]}}
        conn.getRandomSongs = lambda count: {'randomSongs': {'song': [_song('s5')]}}
        conn.getAlbum = lambda album_id: {'album': {'song': [_song('s4')]}}

    def no_songs(self):
        conn = self.connection.conn
        conn.getPlaylist = lambda playlist_id: {'playlist': {'id': playlist_id}}
        conn.getStarred2 = lambda: {'starred2': {}}
        conn.getSongsByGenre = lambda genre, count: {'songsByGenre': {}}
        conn.getRandomSongs = lambda count: {'randomSongs': {}}
        conn.getAlbum = lambda album_id: {'album': {'id': album_id}}

    requests = {
        'playlist': ({'intent': 'NaviSonicPlayPlaylist', 'slots': {'playlist': 'Rock Songs'}}, 's1',
                     "I couldn't find the playlist Rock Songs in the collection."),
        'favourites': ({'intent': 'NaviSonicPlayFavouriteSongs'}, 's3',
                       "You don't have any favourite songs in the collection."),
        'genre': ({'intent': 'NaviSonicPlayMusicByGenre', 'slots': {'genre': 'rock'}}, 's2',
                  "I couldn't find any rock songs in the collection."),
        'random': ({'intent': 'NaviSonicPlayMusicRandom'}, 's5', "I couldn't find any songs in the collection."),
        'album': ({'intent': 'NaviSonicPlayAlbumByArtist', 'slots': {'album': 'Seasoning'}}, 's4',
                  "I couldn't find the album Seasoning in the collection."),
        'album by artist': ({'intent': 'NaviSonicPlayAlbumByArtist',
                             'slots': {'album': 'Seasoning', 'artist': 'Salt & Pepper'}}, 's4',
                            "I couldn't find an album called Seasoning by Salt and Pepper in the collection."),
        'artist': ({'intent': 'NaviSonicPlayMusicByArtist', 'slots': {'artist': 'Salt & Pepper'}}, 's4',
                   "I couldn't find the artist Salt and Pepper in the collection."),
    }

    def test_one_track_plays(self):
        self.one_song()
        for name, (request, song_id, _) in self.requests.items():
            with self.subTest(name):
                response = self.invoke(**request)

                self.assertEqual(self.play_directive(response)['audioItem']['stream']['token'], song_id)
                self.assertEqual(self.play_queue.get_queue_count(), 0)

    def test_no_tracks_is_not_found(self):
        self.no_songs()
        for name, (request, _, reply) in self.requests.items():
            with self.subTest(name):
                response = self.invoke(**request)

                self.assertEqual(self.speech(response), f'<speak>{reply}</speak>')
                self.assertNotIn('directives', response)

    def test_new_request_stops_the_previous_background_worker(self):
        worker = mock.Mock()
        app.backgroundProcess = worker

        self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'Rock Songs'})

        worker.terminate.assert_called_once_with()
        worker.join.assert_called_once_with()
        self.assertEqual(self.play_queue.get_queue_count(), 2)


class EmptySearchTest(SkillTestCase):
    """Navidrome leaves out the lists it has no results for"""

    def test_missing_result_lists(self):
        replies = {
            'artist only': {'artist': [{'id': 'ar1', 'name': 'The Testers'}]},
            'album only': {'album': [{'id': 'al1', 'name': 'First Light', 'songCount': 2}]},
            'song only': {'song': [_song('s1')]},
            'nothing': {},
            'no search result': None,
        }
        for name, result in replies.items():
            self.connection.conn.search3 = lambda term, result=result: {} if result is None else {'searchResult3': result}
            with self.subTest(name):
                self.assertIsNone(self.connection.search_artist('x') if 'artist' not in name else None)
                self.assertIsNone(self.connection.search_album('x') if 'album' not in name else None)
                self.assertIsNone(self.connection.search_song('x') if 'song' not in name else None)

    def test_song_by_artist_without_songs(self):
        self.connection.conn.search3 = lambda term: {'searchResult3': {'artist': [{'id': 'ar1', 'name': 'The Testers'}]}}

        response = self.invoke(intent='NaviSonicPlaySongByArtist', slots={'song': 'Nope', 'artist': 'The Testers'})

        self.assertEqual(self.speech(response),
                         "<speak>I couldn't find a song called Nope by The Testers in the collection.</speak>")

    def test_album_without_matches(self):
        self.connection.conn.search3 = lambda term: {'searchResult3': {'song': [_song('s1')]}}

        response = self.invoke(intent='NaviSonicPlayAlbumByArtist', slots={'album': 'Nope'})

        self.assertEqual(self.speech(response), "<speak>I couldn't find the album Nope in the collection.</speak>")

    def test_artist_without_albums(self):
        self.connection.conn.getArtist = lambda artist_id: {'artist': {'id': artist_id}}

        response = self.invoke(intent='NaviSonicPlayMusicByArtist', slots={'artist': 'The Testers'})

        self.assertEqual(self.speech(response), "<speak>I couldn't find the artist The Testers in the collection.</speak>")

    def test_no_playlists(self):
        self.connection.conn.getPlaylists = lambda: {'playlists': {}}

        response = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'Rock Songs'})

        self.assertEqual(self.speech(response), "<speak>I couldn't find the playlist Rock Songs in the collection.</speak>")


class StreamLinkTest(SkillTestCase):
    """With NAVI_PUBLIC_URL set Alexa gets signed links to the skill"""

    def setUp(self):
        super().setUp()
        self.now = 1_800_000_000
        self.connection.stream_links = StreamLinks('https://skill.example.test', b's' * 32, clock=lambda: self.now)

    def stream(self, response):
        return self.play_directive(response)['audioItem']['stream']

    def test_alexa_gets_a_signed_link(self):
        stream = self.stream(self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'Rock Songs'}))

        self.assertRegex(stream['url'], r'^https://skill\.example\.test/stream/s1\?exp=1800086400&sig=[0-9a-f]{64}$')
        self.assertNotIn('music.example.test', stream['url'])
        self.assertNotIn('t=', stream['url'])

    def test_numeric_track_ids(self):
        self.assertRegex(self.connection.get_song_uri(123), r'^https://skill\.example\.test/stream/123\?exp=')

    def test_tracks_are_queued_without_links(self):
        with mock.patch.object(self.connection, 'get_song_uri', wraps=self.connection.get_song_uri) as get_song_uri:
            self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'Rock Songs'})

        get_song_uri.assert_called_once_with('s1')
        self.assertEqual([track.uri for track in self.play_queue.get_current_queue()], ['', ''])

    def test_links_are_signed_when_handed_to_alexa(self):
        self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'Rock Songs'})
        self.now += 3 * 86400

        nearly_finished = self.stream(self.invoke(request_type='AudioPlayer.PlaybackNearlyFinished'))
        self.assertIn(f'/stream/s4?exp={self.now + 86400}&', nearly_finished['url'])

        self.now += 600
        self.play_queue.current_track.offset = 5000
        resumed = self.stream(self.invoke(intent='AMAZON.ResumeIntent'))
        self.assertIn(f'?exp={self.now + 86400}&', resumed['url'])
        self.assertEqual(resumed['offsetInMilliseconds'], 5000)



class PlaylistByNameTest(SkillTestCase):
    """Playlists are found by a forgiving match on their spoken name"""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(support.PLAYLISTS, {
            'pl2': ('Musica anni 80', ['s3', 's5']),
            'pl3': ('Rock Italiano', ['s2']),
            'pl4': ('Italiano Rock', ['s4']),
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_spoken_name_in_italian(self):
        response = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'la playlist musica anni ottanta'},
                               locale='it-IT')

        self.assertEqual(self.speech(response), '<speak>Metto la playlist Musica anni 80.</speak>')
        self.assertEqual(self.play_directive(response)['audioItem']['stream']['token'], 's3')

    def test_spoken_name_in_english(self):
        response = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'my rock song'}, locale='en-GB')

        self.assertEqual(self.speech(response), '<speak>Playing playlist Rock Songs</speak>')

    def test_shuffle(self):
        with mock.patch.object(app.random, 'shuffle', side_effect=lambda songs: songs.reverse()) as shuffle:
            english = self.invoke(intent='NaviSonicShufflePlaylist', slots={'playlist': 'rock songs'})
            italian = self.invoke(intent='NaviSonicShufflePlaylist', slots={'playlist': 'rock songs'}, locale='it-IT')

        self.assertEqual(shuffle.call_count, 2)
        self.assertEqual(self.speech(english), '<speak>Shuffling playlist Rock Songs</speak>')
        self.assertEqual(self.speech(italian), '<speak>Metto la playlist Rock Songs in ordine casuale.</speak>')
        self.assertEqual(self.play_directive(english)['audioItem']['stream']['token'], 's2')

    def test_did_you_mean(self):
        envelope = self.invoke_envelope(intent='NaviSonicShufflePlaylist', slots={'playlist': 'songs'})
        response = envelope['response']

        self.assertEqual(self.speech(response),
                         "<speak>I couldn't find the playlist songs. Did you mean Rock Songs?</speak>")
        self.assertEqual(response['reprompt']['outputSpeech']['ssml'],
                         '<speak>Did you mean the playlist Rock Songs?</speak>')
        self.assertFalse(response['shouldEndSession'])
        self.assertNotIn('directives', response)
        self.assertEqual(envelope['sessionAttributes'], {'playlist_suggestion': {'id': 'pl1', 'shuffle': True}})

        italian = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'songs'}, locale='it-IT')
        self.assertEqual(self.speech(italian), '<speak>Non trovo la playlist songs. Intendevi Rock Songs?</speak>')

    def test_yes_plays_the_suggestion(self):
        attributes = {'playlist_suggestion': {'id': 'pl2', 'shuffle': False}}

        response = self.invoke(intent='AMAZON.YesIntent', session_attributes=attributes, locale='it-IT')

        self.assertEqual(self.speech(response), '<speak>Metto la playlist Musica anni 80.</speak>')
        self.assertEqual(self.play_directive(response)['audioItem']['stream']['token'], 's3')

    def test_yes_without_a_valid_suggestion(self):
        for attributes in (None, {'playlist_suggestion': {'id': 'pl9', 'shuffle': False}},
                           {'playlist_suggestion': {'id': ['pl1'], 'shuffle': False}},
                           {'playlist_suggestion': {'id': 'pl1', 'shuffle': 'yes'}},
                           {'playlist_suggestion': 'pl1'}):
            with self.subTest(attributes=attributes):
                response = self.invoke(intent='AMAZON.YesIntent', session_attributes=attributes)

                self.assertEqual(self.speech(response),
                                 "<speak>Sorry, I didn't get that. Can you please say it again!!</speak>")
                self.assertNotIn('directives', response)

    def test_no_ends_the_session(self):
        envelope = self.invoke_envelope(intent='AMAZON.NoIntent', locale='it-IT',
                                        session_attributes={'playlist_suggestion': {'id': 'pl1', 'shuffle': False}})

        self.assertEqual(self.speech(envelope['response']), '<speak>Va bene.</speak>')
        self.assertTrue(envelope['response']['shouldEndSession'])
        self.assertNotIn('directives', envelope['response'])

    def test_ties_list_the_names(self):
        envelope = self.invoke_envelope(intent='NaviSonicPlayPlaylist', slots={'playlist': 'rock italiana'},
                                        session_attributes={'playlist_suggestion': {'id': 'pl1', 'shuffle': False}})
        english = envelope['response']
        self.assertEqual(envelope['sessionAttributes'], {})
        italian = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'rock italiana'}, locale='it-IT')

        self.assertEqual(self.speech(english), '<speak>I found more than one playlist like rock italiana: '
                                               'Rock Italiano and Italiano Rock. '
                                               'Say, for example, play the playlist Rock Italiano.</speak>')
        self.assertEqual(english['reprompt']['outputSpeech']['ssml'],
                         '<speak>Say, for example, play the playlist Rock Italiano.</speak>')
        self.assertEqual(self.speech(italian), '<speak>Ho trovato più playlist simili a rock italiana: '
                                               'Rock Italiano e Italiano Rock. '
                                               'Dimmi, per esempio: metti la playlist Rock Italiano.</speak>')
        self.assertNotIn('directives', english)

    def test_close_names_are_listed(self):
        support.PLAYLISTS.update({'pl5': ('Party Mix 1', ['s1']), 'pl6': ('Party Mix 2', ['s2'])})

        response = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'party mix'}, locale='it-IT')

        self.assertEqual(self.speech(response), '<speak>Non trovo la playlist party mix. Le più simili sono '
                                                'Party Mix 1 e Party Mix 2. '
                                                'Dimmi, per esempio: metti la playlist Party Mix 1.</speak>')
        self.assertEqual(response['reprompt']['outputSpeech']['ssml'],
                         '<speak>Dimmi, per esempio: metti la playlist Party Mix 1.</speak>')

    def test_names_that_sound_the_same_play_the_first(self):
        support.PLAYLISTS.update({'pl5': ('Top 20', ['s5']), 'pl6': ('Top Twenty', ['s1'])})

        response = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'top venti'}, locale='it-IT')

        self.assertEqual(self.speech(response), '<speak>Metto la playlist Top 20.</speak>')

    def test_shuffle_words_after_the_name(self):
        for spoken, locale in (('rock songs on shuffle', 'en-US'), ('rock songs shuffled', 'en-GB'),
                               ('rock songs in ordine casuale', 'it-IT'), ('Rock Songs in modalità casuale', 'it-IT')):
            with self.subTest(spoken=spoken):
                with mock.patch.object(app.random, 'shuffle') as shuffle:
                    response = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': spoken}, locale=locale)

                shuffle.assert_called_once()
                self.assertIn('Rock Songs', self.speech(response))
                self.play_directive(response)

    def test_shuffle_words_after_a_long_name(self):
        support.PLAYLISTS['pl5'] = ('Musica rilassante per lavorare e studiare', ['s5', 's1'])

        with mock.patch.object(app.random, 'shuffle') as shuffle:
            response = self.invoke(intent='NaviSonicPlayPlaylist', locale='it-IT',
                                   slots={'playlist': 'musica rilassante per lavorare e studiare shuffled'})

        shuffle.assert_called_once()
        self.assertEqual(self.speech(response),
                         '<speak>Metto la playlist Musica rilassante per lavorare e studiare in ordine casuale.</speak>')

    def test_a_name_ending_with_shuffle_words(self):
        support.PLAYLISTS['pl5'] = ('Jazz on shuffle', ['s5'])

        with mock.patch.object(app.random, 'shuffle') as shuffle:
            response = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'jazz on shuffle'})

        shuffle.assert_not_called()
        self.assertEqual(self.speech(response), '<speak>Playing playlist Jazz on shuffle</speak>')

    def test_a_suggestion_only_answers_the_next_request(self):
        attributes = {'playlist_suggestion': {'id': 'pl1', 'shuffle': False}}

        envelope = self.invoke_envelope(intent='AMAZON.HelpIntent', session_attributes=attributes)

        self.assertEqual(envelope['sessionAttributes'], {})

    def test_audio_player_requests_have_no_session(self):
        self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'Rock Songs'})
        request = support.envelope(request_type='AudioPlayer.PlaybackNearlyFinished')
        del request['session']

        response = self.skill.invoke(
            request_envelope=self.serializer.deserialize(support.json.dumps(request), support.RequestEnvelope),
            context=None)

        self.assertEqual(response.response.directives[0].audio_item.stream.token, 's4')

    def test_album_by_artist_with_close_names_is_not_found(self):
        self.connection.conn.getArtist = lambda artist_id: {'artist': {'album': [
            {'id': 'al1', 'name': 'Volume 2', 'songCount': 2}, {'id': 'al2', 'name': 'Volume 3', 'songCount': 1}]}}

        response = self.invoke(intent='NaviSonicPlayAlbumByArtist', slots={'album': 'volume 4', 'artist': 'The Testers'})

        self.assertEqual(self.speech(response),
                         "<speak>I couldn't find an album called volume 4 by The Testers in the collection.</speak>")

    def test_album_by_artist_says_the_album_name(self):
        response = self.invoke(intent='NaviSonicPlayAlbumByArtist', slots={'album': 'seasonin', 'artist': 'Salt & Pepper'})

        self.assertEqual(self.speech(response), '<speak>Playing Seasoning by: Salt and Pepper</speak>')

    def test_a_direct_match_drops_an_old_suggestion(self):
        support.PLAYLISTS['pl5'] = ('Empty', [])

        envelope = self.invoke_envelope(intent='NaviSonicPlayPlaylist', slots={'playlist': 'empty'},
                                        session_attributes={'playlist_suggestion': {'id': 'pl1', 'shuffle': False}})

        self.assertEqual(self.speech(envelope['response']),
                         "<speak>I couldn't find the playlist Empty in the collection.</speak>")
        self.assertFalse(envelope['response']['shouldEndSession'])
        self.assertEqual(envelope['sessionAttributes'], {})

    def test_missing_name(self):
        english = self.invoke(intent='NaviSonicPlayPlaylist')
        italian = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': '  '}, locale='it-IT')

        self.assertEqual(self.speech(english),
                         '<speak>Which playlist would you like? Say play the playlist, then its name.</speak>')
        self.assertEqual(self.speech(italian),
                         '<speak>Quale playlist vuoi ascoltare? Dimmi metti la playlist, e poi il nome.</speak>')
        self.assertFalse(english['shouldEndSession'])

    def test_hostile_name(self):
        response = self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': '<audio src="x"/>\x00' * 5000})

        speech = self.speech(response)
        self.assertTrue(speech.startswith("<speak>I couldn't find the playlist audio src"), speech)
        self.assertNotIn('<audio', speech)
        self.assertLess(len(speech), 400)
        self.assertNotIn('directives', response)

    def test_album_by_artist_is_matched_loosely(self):
        response = self.invoke(intent='NaviSonicPlayAlbumByArtist',
                               slots={'album': 'the seasonin', 'artist': 'Salt & Pepper'})

        self.assertEqual(self.play_directive(response)['audioItem']['stream']['token'], 's4')


class EndOfQueueTest(SkillTestCase):
    """Running past either end of the queue never raises"""

    def play_to_the_last_track(self):
        self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'Rock Songs'})
        self.invoke(intent='AMAZON.NextIntent')
        response = self.invoke(intent='AMAZON.NextIntent')
        self.assertEqual(self.play_directive(response)['audioItem']['stream']['token'], 's2')

    def test_next_after_the_last_track(self):
        self.play_to_the_last_track()

        english = self.invoke(intent='AMAZON.NextIntent')
        italian = self.invoke(intent='AMAZON.NextIntent', locale='it-IT')

        self.assertEqual(self.speech(english), '<speak>There are no more tracks in the queue.</speak>')
        self.assertEqual(self.speech(italian), '<speak>Non ci sono altri brani in coda.</speak>')
        self.assertNotIn('directives', english)
        self.assertEqual(self.play_queue.get_current_track().id, 's2')

    def test_audio_player_requests_after_the_last_track(self):
        self.play_to_the_last_track()

        for request_type in ('AudioPlayer.PlaybackNearlyFinished', 'PlaybackController.NextCommandIssued',
                             'AudioPlayer.PlaybackFailed', 'AudioPlayer.PlaybackFinished'):
            with self.subTest(request_type=request_type):
                response = self.invoke(request_type=request_type)

                self.assertNotIn('directives', response)
                self.assertNotIn('outputSpeech', response)

        self.assertEqual(self.connection.conn.scrobbled, ['s2'])

    def test_previous_before_the_first_track(self):
        self.invoke(intent='NaviSonicPlayPlaylist', slots={'playlist': 'Rock Songs'})

        response = self.invoke(intent='AMAZON.PreviousIntent', locale='it-IT')

        self.assertEqual(self.speech(response), "<speak>Non c'è un brano precedente.</speak>")
        self.assertEqual(self.play_queue.get_queue_count(), 2)
        self.assertEqual(self.play_queue.get_current_track().id, 's1')

    def test_resume_with_an_empty_queue(self):
        response = self.invoke(intent='AMAZON.ResumeIntent')

        self.assertEqual(self.speech(response), '<speak>There are no more tracks in the queue.</speak>')

    def test_queue_methods_on_empty_deques(self):
        play_queue = MediaQueue()

        self.assertIsNone(play_queue.get_next_track())
        self.assertIsNone(play_queue.get_previous_track())
        self.assertIsNone(play_queue.enqueue_next_track())
        self.assertEqual((play_queue.get_queue_count(), play_queue.get_history_count()), (0, 0))


if __name__ == '__main__':
    unittest.main()
