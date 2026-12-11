from datetime import datetime
from flask import Flask, render_template, request as flask_request
from flask.wrappers import Response as FlaskResponse
import logging
from multiprocessing import Process
from multiprocessing.managers import BaseManager
import os
import random
import re
import sys
from typing import Mapping, Optional, Union

from ask_sdk_core.skill import CustomSkill
from ask_sdk_core.skill_builder import SkillBuilder
from ask_sdk_core.dispatch_components import AbstractRequestHandler, AbstractRequestInterceptor, AbstractResponseInterceptor
from ask_sdk_core.utils import is_request_type, is_intent_name, get_slot_value_v2, get_intent_name, get_request_type
from ask_sdk_core.handler_input import HandlerInput
from ask_sdk_model import Response
from ask_sdk_core.dispatch_components import AbstractExceptionHandler
from ask_sdk_core.exceptions import SerializationException
from ask_sdk_core.serialize import DefaultSerializer
from ask_sdk_model import RequestEnvelope
from flask_ask_sdk.skill_adapter import SkillAdapter

import asknavidrome.name_match as name_match
import asknavidrome.subsonic_api as api
import asknavidrome.media_queue as queue
import asknavidrome.controller as controller
from asknavidrome.track import Track
import asknavidrome.strings as strings
import asknavidrome.stream_proxy as stream_proxy
from werkzeug.exceptions import BadRequest
from werkzeug.serving import WSGIRequestHandler

# Setup Logging
logger = logging.getLogger()  # Create logger
level = logging.getLevelName('DEBUG')
logger.setLevel(level)  # Set logger log level

log_formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')


class RedactCredentials(logging.Filter):
    """Hide Subsonic credentials and link signatures in logged URLs

    Access logs and HTTP client debug logs print full URLs, including the query string.
    """

    pattern = re.compile(r'([?&](?:t|s|p|sig)=)[^&\s"\']*')

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            # The handler would print msg and args unredacted when it reports the broken call
            message = f'{record.msg} {record.args!r}'
            record.args = None
            record.msg = message

        redacted = self.pattern.sub(r'\1[redacted]', message)

        if redacted != message:
            record.msg = redacted
            record.args = None

        return True


handler = logging.StreamHandler(sys.stdout)
handler.setLevel(level)
handler.setFormatter(log_formatter)
handler.addFilter(RedactCredentials())

logger.addHandler(handler)

REQUIRED_SETTINGS = (
    ('NAVI_SKILL_ID', 'The Alexa skill ID'),
    ('NAVI_SONG_COUNT', 'The minimum song count'),
    ('NAVI_URL', 'The URL of the Navidrome server'),
    ('NAVI_USER', 'The Navidrome user name'),
    ('NAVI_PASS', 'The Navidrome password'),
    ('NAVI_PORT', 'The Navidrome port'),
    ('NAVI_API_PATH', 'The Navidrome API path'),
    ('NAVI_API_VER', 'The Navidrome API version'),
)

#: Settings that must be whole numbers, with their allowed range
NUMERIC_SETTINGS = {
    'NAVI_SONG_COUNT': (1, 10000),
    'NAVI_PORT': (1, 65535),
}

#: Session attribute holding the playlist offered with "did you mean ...?"
PLAYLIST_SUGGESTION = 'playlist_suggestion'

#: Words after a playlist name that ask for random order, in English and Italian
SHUFFLE_SUFFIX = re.compile(r'\s+(?:on shuffle|shuffled|in ordine casuale|in modalit[aà] casuale)$', re.IGNORECASE)

# Set by create_app() when the web service starts
connection = None
play_queue = None
manager = None
min_song_count = None
navidrome_log_level = 0

# Variable to store the additional thread used to populate large playlists
# this is used to avoid concurrency issues if there is an attempt to load multiple playlists
# at the same time.
backgroundProcess = None


def load_config(environ: Mapping[str, str] = os.environ) -> 'dict[str, Union[str, int]]':
    """Read the required settings from the environment

    :param environ: The environment to read, defaults to os.environ
    :return: A dictionary of setting names and values, numeric settings are converted to int
    :rtype: dict
    :raises NameError: If a required setting is missing
    :raises ValueError: If a numeric setting is not a whole number in its allowed range
    """

    config = {}

    for name, description in REQUIRED_SETTINGS:
        if name not in environ:
            logger.error(f'{description} was not found! ({name})')
            raise NameError(name)

        config[name] = environ[name]

        if name in NUMERIC_SETTINGS:
            low, high = NUMERIC_SETTINGS[name]
            value = config[name].strip()

            if not (value.isascii() and value.isdigit() and low <= int(value) <= high):
                raise ValueError(f'{name} must be a whole number from {low} to {high}, got {config[name]!r}')

            config[name] = int(value)

        if name == 'NAVI_PASS':
            logger.info(f'{description} is set')
        else:
            logger.info(f'{description} is set to: {config[name]}')

    return config


def set_log_level(environ: Mapping[str, str] = os.environ) -> int:
    """Set the log level from NAVI_DEBUG

    :param environ: The environment to read, defaults to os.environ
    :return: The debug level, 0 to 3
    :rtype: int
    """

    try:
        log_level = int(environ.get('NAVI_DEBUG', 0))
    except ValueError:
        log_level = 0

    if log_level == 1:
        # Info messages and higher
        logger.setLevel(logging.INFO)
        logger.info('Log level set to INFO')

    elif log_level in (2, 3):
        # 2: Debug with request and response interceptors
        # 3: Debug with request / response interceptors and Web GUI
        logger.setLevel(logging.DEBUG)
        logger.debug('Log level set to DEBUG')

    else:
        # Warnings and higher, also used for invalid values
        log_level = 0
        logger.setLevel(logging.WARNING)
        logger.warning('Log level set to WARNING')

    return log_level


#
# Handler Classes
#

class LaunchRequestHandler(AbstractRequestHandler):
    """Handle LaunchRequest and NavigateHomeIntent"""

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (
            is_request_type('LaunchRequest')(handler_input) or
            is_intent_name('AMAZON.NavigateHomeIntent')(handler_input)
        )

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In LaunchRequestHandler')

        connection.ping()
        speech = get_speech(handler_input, 'launch')

        handler_input.response_builder.speak(speech).ask(speech)
        return handler_input.response_builder.response


class CheckAudioInterfaceHandler(AbstractRequestHandler):
    """Check if device supports audio play.

    This can be used as the first handler to be checked, before invoking
    other handlers, thus making the skill respond to unsupported devices
    without doing much processing.
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        if handler_input.request_envelope.context.system.device:
            # Since skill events won't have device information
            return handler_input.request_envelope.context.system.device.supported_interfaces.audio_player is None
        else:
            return False

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In CheckAudioInterfaceHandler')

        logger.warning('The request does not list the AudioPlayer interface: either the device cannot play audio '
                       'or Audio Player is not enabled under Interfaces in the Alexa developer console')

        text = get_speech(handler_input, 'device_not_supported')
        handler_input.response_builder.speak(text).set_should_end_session(True)

        return handler_input.response_builder.response


class SkillEventHandler(AbstractRequestHandler):
    """Close session for skill events or when session ends.

    Handler to handle session end or skill events (SkillEnabled,
    SkillDisabled etc.)
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (handler_input.request_envelope.request.object_type.startswith(
                'AlexaSkillEvent') or
                is_request_type('SessionEndedRequest')(handler_input))

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In SkillEventHandler')

        return handler_input.response_builder.response


class HelpHandler(AbstractRequestHandler):
    """Handle HelpIntent"""

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name('AMAZON.HelpIntent')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In HelpHandler')

        text = get_speech(handler_input, 'help')
        handler_input.response_builder.speak(text)

        return handler_input.response_builder.response


class NaviSonicPlayMusicByArtist(AbstractRequestHandler):
    """Handle NaviSonicPlayMusicByArtist

    Play a selection of songs for the given artist
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name('NaviSonicPlayMusicByArtist')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In NaviSonicPlayMusicByArtist')

        # Get the requested artist
        artist = get_slot_value_v2(handler_input, 'artist')

        # Search for an artist
        artist_lookup = connection.search_artist(artist.value)

        if artist_lookup is None:
            text = get_speech(handler_input, 'artist_not_found', artist=artist.value)
            handler_input.response_builder.speak(text).ask(text)

            return handler_input.response_builder.response

        else:
            # Get a list of albums by the artist
            artist_album_lookup = connection.albums_by_artist(artist_lookup[0].get('id'))

            # Build a list of songs to play
            song_id_list = connection.build_song_list_from_albums(artist_album_lookup, min_song_count)

            if not song_id_list:
                text = get_speech(handler_input, 'artist_not_found', artist=artist.value)
                handler_input.response_builder.speak(text).ask(text)

                return handler_input.response_builder.response

            replace_queue(song_id_list)

            speech = get_speech(handler_input, 'playing_artist', artist=artist.value)
            logger.info(speech)

            card = {'title': 'AskNavidrome',
                    'text': speech
                    }

            play_queue.shuffle()
            track_details = play_queue.get_next_track()
            return play_track('play', speech, card, track_details, handler_input)


class NaviSonicPlayAlbumByArtist(AbstractRequestHandler):
    """Handle NaviSonicPlayAlbumByArtist

    Play a given album by a given artist
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name('NaviSonicPlayAlbumByArtist')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In NaviSonicPlayAlbumByArtist')

        # Get variables from intent
        artist = get_slot_value_v2(handler_input, 'artist')
        album = get_slot_value_v2(handler_input, 'album')

        if artist is not None and album is not None:
            # Play album by artist method
            logger.debug(f'Searching for the album {album.value} by {artist.value}')

            # Search for an artist
            artist_lookup = connection.search_artist(artist.value)

            if artist_lookup is None:
                text = get_speech(handler_input, 'artist_not_found', artist=artist.value)
                handler_input.response_builder.speak(text).ask(text)

                return handler_input.response_builder.response

            else:
                artist_album_lookup = connection.albums_by_artist(artist_lookup[0].get('id'))

                match = name_match.match_name(album.value, artist_album_lookup, lambda item: item.get('name'))
                # Albums with the same name (reissues) all play, close names only when one stands out
                result = match.matches if match.exact or len(match.matches) == 1 else []

                song_id_list = connection.build_song_list_from_albums(result, -1) if result else []

                if not song_id_list:
                    text = get_speech(handler_input, 'album_by_artist_not_found', album=album.value, artist=artist.value)
                    handler_input.response_builder.speak(text).ask(text)

                    return handler_input.response_builder.response

                replace_queue(song_id_list)

                speech = get_speech(handler_input, 'playing_album_by_artist', album=result[0].get('name'),
                                    artist=artist.value)
                logger.info(speech)
                card = {'title': 'AskNavidrome',
                        'text': speech
                        }
                track_details = play_queue.get_next_track()

                return play_track('play', speech, card, track_details, handler_input)

        elif artist is None and album:
            # Play album method
            logger.debug(f'Searching for the album {album.value}')

            result = connection.search_album(album.value)
            song_id_list = connection.build_song_list_from_albums(result, -1) if result else []

            if not song_id_list:
                text = get_speech(handler_input, 'album_not_found', album=album.value)
                handler_input.response_builder.speak(text).ask(text)

                return handler_input.response_builder.response

            else:
                replace_queue(song_id_list)

                speech = get_speech(handler_input, 'playing_album', album=album.value)
                logger.info(speech)
                card = {'title': 'AskNavidrome',
                        'text': speech
                        }
                track_details = play_queue.get_next_track()

                return play_track('play', speech, card, track_details, handler_input)


class NaviSonicPlaySongByArtist(AbstractRequestHandler):
    """Handle the NaviSonicPlaySongByArtist intent

    Play the given song by the given artist if it exists in the
    collection.
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name('NaviSonicPlaySongByArtist')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In NaviSonicPlaySongByArtist')

        # Get variables from intent
        artist = get_slot_value_v2(handler_input, 'artist')
        song = get_slot_value_v2(handler_input, 'song')

        logger.debug(f'Searching for the song {song.value} by {artist.value}')

        # Search for the artist
        artist_lookup = connection.search_artist(artist.value)

        if artist_lookup is None:
            text = get_speech(handler_input, 'artist_not_found', artist=artist.value)
            handler_input.response_builder.speak(text).ask(text)

            return handler_input.response_builder.response

        else:
            artist_id = artist_lookup[0].get('id')

            # Search for song
            song_list = connection.search_song(song.value)

            # Search for song by given artist.
            song_dets = [item.get('id') for item in song_list or [] if item.get('artistId') == artist_id]

            if not song_dets:
                text = get_speech(handler_input, 'song_not_found', song=song.value, artist=artist.value)
                handler_input.response_builder.speak(text).ask(text)

                return handler_input.response_builder.response

            replace_queue(song_dets)

            speech = get_speech(handler_input, 'playing_song', song=song.value, artist=artist.value)
            logger.info(speech)
            card = {'title': 'AskNavidrome',
                    'text': speech
                    }
            track_details = play_queue.get_next_track()

            return play_track('play', speech, card, track_details, handler_input)


class NaviSonicPlayPlaylist(AbstractRequestHandler):
    """Handle NaviSonicPlayPlaylist and NaviSonicShufflePlaylist

    Play the playlist whose name is closest to the spoken one, or suggest close names
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (is_intent_name('NaviSonicPlayPlaylist')(handler_input) or
                is_intent_name('NaviSonicShufflePlaylist')(handler_input))

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In NaviSonicPlayPlaylist')

        shuffle = is_intent_name('NaviSonicShufflePlaylist')(handler_input)
        playlist = get_slot_value_v2(handler_input, 'playlist')
        spoken = ((playlist.value if playlist else None) or '')[:name_match.MAX_LENGTH].strip()

        if not spoken:
            text = get_speech(handler_input, 'which_playlist')
            handler_input.response_builder.speak(text).ask(text)

            return handler_input.response_builder.response

        result = connection.search_playlist(spoken)

        # The free-text slot can swallow words said after the name
        unshuffled = SHUFFLE_SUFFIX.sub('', spoken)
        if unshuffled != spoken and not result.exact:
            stripped = connection.search_playlist(unshuffled)
            if stripped.matches or not result.matches:
                spoken, shuffle, result = unshuffled, True, stripped

        # Names that are the same once spoken cannot be told apart by asking, so the first one plays
        if len(result.matches) == 1 or (result.matches and result.exact):
            return play_playlist(handler_input, result.matches[0], shuffle)

        return suggest_playlists(handler_input, spoken, result, shuffle)


class PlaylistSuggestionHandler(AbstractRequestHandler):
    """Handle AMAZON.YesIntent and AMAZON.NoIntent after the skill asked "did you mean ...?" """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (is_intent_name('AMAZON.YesIntent')(handler_input) or
                is_intent_name('AMAZON.NoIntent')(handler_input))

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In PlaylistSuggestionHandler')

        suggestion = handler_input.attributes_manager.request_attributes.get(PLAYLIST_SUGGESTION)

        if is_intent_name('AMAZON.NoIntent')(handler_input):
            handler_input.response_builder.speak(get_speech(handler_input, 'ok')).set_should_end_session(True)

            return handler_input.response_builder.response

        # Session attributes come back from the client, so only an ID that is still a playlist is played
        if (isinstance(suggestion, dict) and isinstance(suggestion.get('id'), str) and
                isinstance(suggestion.get('shuffle'), bool)):
            for item in connection.get_playlists():
                if item.get('id') == suggestion['id']:
                    return play_playlist(handler_input, item, suggestion['shuffle'])

        speech = get_speech(handler_input, 'not_understood')
        handler_input.response_builder.speak(speech).ask(speech)

        return handler_input.response_builder.response


class NaviSonicPlayMusicByGenre(AbstractRequestHandler):
    """ Play songs from the given genre

    50 tracks from the given genre are shuffled and played
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name('NaviSonicPlayMusicByGenre')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In NaviSonicPlayMusicByGenre')

        # Get the requested genre
        genre = get_slot_value_v2(handler_input, 'genre')

        song_id_list = connection.build_song_list_from_genre(genre.value, min_song_count)

        if song_id_list is None:
            text = get_speech(handler_input, 'genre_not_found', genre=genre.value)
            handler_input.response_builder.speak(text).ask(text)

            return handler_input.response_builder.response

        else:
            random.shuffle(song_id_list)
            replace_queue(song_id_list)

            speech = get_speech(handler_input, 'playing_genre', genre=genre.value)
            logger.info(speech)
            card = {'title': 'AskNavidrome',
                    'text': speech
                    }
            track_details = play_queue.get_next_track()

            return play_track('play', speech, card, track_details, handler_input)


class NaviSonicPlayMusicRandom(AbstractRequestHandler):
    """Handle the NaviSonicPlayMusicRandom intent

    Play a random selection of music.
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name('NaviSonicPlayMusicRandom')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In NaviSonicPlayMusicRandom')

        song_id_list = connection.build_random_song_list(min_song_count)

        if song_id_list is None:
            text = get_speech(handler_input, 'no_songs')
            handler_input.response_builder.speak(text).ask(text)

            return handler_input.response_builder.response

        else:
            random.shuffle(song_id_list)
            replace_queue(song_id_list)

            speech = get_speech(handler_input, 'playing_random')
            logger.info(speech)
            card = {'title': 'AskNavidrome',
                    'text': speech
                    }
            track_details = play_queue.get_next_track()

            return play_track('play', speech, card, track_details, handler_input)


class NaviSonicPlayFavouriteSongs(AbstractRequestHandler):
    """Handle the NaviSonicPlayFavouriteSongs intent

    Play all starred / liked songs, songs are automatically shuffled.
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name('NaviSonicPlayFavouriteSongs')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In NaviSonicPlayFavouriteSongs')

        song_id_list = connection.build_song_list_from_favourites()

        if song_id_list is None:
            text = get_speech(handler_input, 'no_favourites')
            handler_input.response_builder.speak(text).ask(text)

            return handler_input.response_builder.response

        else:
            random.shuffle(song_id_list)
            replace_queue(song_id_list)

            speech = get_speech(handler_input, 'playing_favourites')
            logger.info(speech)
            card = {'title': 'AskNavidrome',
                    'text': speech
                    }
            track_details = play_queue.get_next_track()

            return play_track('play', speech, card, track_details, handler_input)


class NaviSonicRandomiseQueue(AbstractRequestHandler):
    """Handle NaviSonicRandomiseQueue Intent

    Shuffle the current play queue
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name('NaviSonicRandomiseQueue')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In NaviSonicRandomiseQueue Handler')

        play_queue.shuffle()
        play_queue.sync()

        return handler_input.response_builder.response


class NaviSonicSongDetails(AbstractRequestHandler):
    """Handle NaviSonicSongDetails Intent

    Returns information on the track that is currently playing
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name('NaviSonicSongDetails')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In NaviSonicSongDetails Handler')

        current_track = play_queue.get_current_track()

        text = get_speech(handler_input, 'song_details',
                          title=current_track.title, artist=current_track.artist, album=current_track.album)
        handler_input.response_builder.speak(text)

        return handler_input.response_builder.response


class NaviSonicStarSong(AbstractRequestHandler):
    """Handle NaviSonicStarSong Intent

    Star / favourite the current song
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name('NaviSonicStarSong')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In NaviSonicStarSong Handler')

        current_track = play_queue.get_current_track()

        song_id = current_track.id
        connection.star_entry(song_id, 'song')

        return handler_input.response_builder.response


class NaviSonicUnstarSong(AbstractRequestHandler):
    """Handle NaviSonicUnstarSong Intent

    Star / favourite the current song
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name('NaviSonicUnstarSong')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In NaviSonicUnstarSong Handler')

        current_track = play_queue.get_current_track()

        song_id = current_track.id
        connection.star_entry(song_id, 'song')
        connection.unstar_entry(song_id, 'song')

        return handler_input.response_builder.response

#
# AudioPlayer Handlers
#


class PlaybackStartedHandler(AbstractRequestHandler):
    """AudioPlayer.PlaybackStarted Directive received.

    Confirming that the requested audio file began playing.
    Do not send any specific response.
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type('AudioPlayer.PlaybackStarted')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In PlaybackStartedHandler')
        logger.info('Playback started')

        return handler_input.response_builder.response


class PlaybackStoppedHandler(AbstractRequestHandler):
    """AudioPlayer.PlaybackStopped Directive received.

    Confirming that the requested audio file stopped playing.
    Do not send any specific response.
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type('AudioPlayer.PlaybackStopped')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In PlaybackStoppedHandler')

        # store the current offset for later resumption
        play_queue.set_current_track_offset(handler_input.request_envelope.request.offset_in_milliseconds)

        current_track = play_queue.get_current_track()
        logger.debug(f'Stored track offset of: {current_track.offset} ms for {current_track.title}')
        logger.info('Playback stopped')

        return handler_input.response_builder.response


class PlaybackNearlyFinishedHandler(AbstractRequestHandler):
    """AudioPlayer.PlaybackNearlyFinished Directive received.

    Replacing queue with the URL again. This should not happen on live streams.
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type('AudioPlayer.PlaybackNearlyFinished')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In PlaybackNearlyFinishedHandler')
        logger.info('Queuing next track...')
        track_details = play_queue.enqueue_next_track()

        if track_details is None:
            return nothing_to_play(handler_input, 'queue_finished')

        return play_track('continue', None, None, track_details, handler_input)


class PlaybackFinishedHandler(AbstractRequestHandler):
    """AudioPlayer.PlaybackFinished Directive received.

    Confirming that the requested audio file completed playing.
    Do not send any specific response.
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type('AudioPlayer.PlaybackFinished')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In PlaybackFinishedHandler')

        # Generate a timestamp in milliseconds for scrobbling
        timestamp_ms = datetime.now().timestamp()
        current_track = play_queue.get_current_track()
        connection.scrobble(current_track.id, timestamp_ms)
        play_queue.get_next_track()

        return handler_input.response_builder.response


class PausePlaybackHandler(AbstractRequestHandler):
    """Handler for stopping audio.

    Handles Stop, Cancel and Pause Intents and PauseCommandIssued event.
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (is_intent_name('AMAZON.StopIntent')(handler_input) or
                is_intent_name('AMAZON.CancelIntent')(handler_input) or
                is_intent_name('AMAZON.PauseIntent')(handler_input))

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In PausePlaybackHandler')
        play_queue.sync()

        return controller.stop(handler_input)


class ResumePlaybackHandler(AbstractRequestHandler):
    """Handler for resuming audio on different events.

    Handles PlayAudio Intent, Resume Intent.
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (is_intent_name('AMAZON.ResumeIntent')(handler_input) or
                is_intent_name('PlayAudio')(handler_input))

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In ResumePlaybackHandler')

        current_track = play_queue.get_current_track()

        if current_track.offset > 0:
            # There is a paused track, continue
            logger.info('Resuming ' + str(current_track.title))
            logger.info('Offset ' + str(current_track.offset))

            return play_track('play', None, None, current_track, handler_input)

        elif play_queue.get_queue_count() > 0 and current_track.offset == 0:
            # No paused tracks but tracks in queue
            logger.info('Resuming - There was no paused track, getting next track from queue')
            track_details = play_queue.get_next_track()

            if track_details is not None:
                return play_track('play', None, None, track_details, handler_input)

        return nothing_to_play(handler_input, 'queue_finished')


class NextPlaybackHandler(AbstractRequestHandler):
    """Handle NextIntent"""

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (is_intent_name('AMAZON.NextIntent')(handler_input) or
                is_request_type('PlaybackController.NextCommandIssued')(handler_input))

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In NextPlaybackHandler')

        track_details = play_queue.get_next_track()

        if track_details is None:
            return nothing_to_play(handler_input, 'queue_finished')

        return play_track('play', None, None, track_details, handler_input, from_start=True)


class PreviousPlaybackHandler(AbstractRequestHandler):
    """Handle PreviousIntent"""

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (is_intent_name('AMAZON.PreviousIntent')(handler_input) or
                is_request_type('PlaybackController.PreviousCommandIssued')(handler_input))

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In PreviousPlaybackHandler')
        track_details = play_queue.get_previous_track()

        if track_details is None:
            return nothing_to_play(handler_input, 'no_previous_track')

        return play_track('play', None, None, track_details, handler_input, from_start=True)


class PlaybackFailedEventHandler(AbstractRequestHandler):
    """AudioPlayer.PlaybackFailed Directive received.

    Logging the error and restarting playing with no output speech.
    """

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type('AudioPlayer.PlaybackFailed')(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        logger.debug('In PlaybackFailedHandler')

        current_track = play_queue.get_current_track()
        song_id = current_track.id

        # Log failure and track ID
        logger.error(f'Playback Failed: {handler_input.request_envelope.request.error}')
        logger.error(f'Failed playing track with ID: {song_id}')

        # Skip to the next track instead of stopping
        track_details = play_queue.get_next_track()

        if track_details is None:
            return nothing_to_play(handler_input, 'queue_finished')

        return play_track('play', None, None, track_details, handler_input, from_start=True)


#
# Exception Handers
#


class SystemExceptionHandler(AbstractExceptionHandler):
    """Handle System.ExceptionEncountered

    Handles exceptions and prints error information
    in the log
    """

    def can_handle(self, handler_input: HandlerInput, exception: Exception) -> bool:
        return is_request_type('System.ExceptionEncountered')(handler_input)

    def handle(self, handler_input: HandlerInput, exception: Exception) -> Response:
        logger.debug('In SystemExceptionHandler')

        # Log the exception
        logger.error(f'System Exception: {exception}')
        logger.error(f'Request Type Was: {get_request_type(handler_input)}')
        error = handler_input.request_envelope.request.to_dict()
        logger.error(f"Details: {error.get('error').get('message')}")

        if get_request_type(handler_input) == 'IntentRequest':
            logger.error(f'Intent Name Was: {get_intent_name(handler_input)}')

        speech = get_speech(handler_input, 'not_understood')
        handler_input.response_builder.speak(speech).ask(speech)

        return handler_input.response_builder.response


class GeneralExceptionHandler(AbstractExceptionHandler):
    """Handle general exceptions

    Handles exceptions and prints error information
    in the log
    """

    def can_handle(self, handler_input: HandlerInput, exception: Exception) -> bool:
        return True

    def handle(self, handler_input: HandlerInput, exception: Exception) -> Response:
        logger.debug('In GeneralExceptionHandler')

        # Log the exception
        logger.error(f'General Exception: {exception}')
        logger.error(f'Request Type Was: {get_request_type(handler_input)}')

        if get_request_type(handler_input) == 'IntentRequest':
            logger.error(f'Intent Name Was: {get_intent_name(handler_input)}')

        speech = get_speech(handler_input, 'not_understood')
        handler_input.response_builder.speak(speech).ask(speech)

        return handler_input.response_builder.response


#
# Request Interceptors
#


class PlaylistSuggestionInterceptor(AbstractRequestInterceptor):
    """Moves the "did you mean ...?" suggestion out of the session

    The suggestion only answers the very next request; a reply that asks it again stores it again.
    """

    def process(self, handler_input: HandlerInput):
        if handler_input.request_envelope.session is not None:
            attributes = handler_input.attributes_manager
            attributes.request_attributes[PLAYLIST_SUGGESTION] = attributes.session_attributes.pop(PLAYLIST_SUGGESTION,
                                                                                                   None)


class LoggingRequestInterceptor(AbstractRequestInterceptor):
    """Intercept all requests

    Intercepts all requests sent to the skill and prints them in the log
    """

    def process(self, handler_input: HandlerInput):
        logger.debug(f'Request received: {handler_input.request_envelope.request}')


class LoggingResponseInterceptor(AbstractResponseInterceptor):
    """Intercept all responses

    Intercepts all responses sent from the skill and prints them in the log
    """

    def process(self, handler_input: HandlerInput, response: Response):
        logger.debug(f'Response sent: {response}')

#
# Functions
#


def sanitise_speech_output(speech_string: str, and_word: str = 'and') -> str:
    """Sanitise speech output inline with the SSML standard

    Speech Synthesis Markup Language (SSML) has certain ASCII characters that are
    reserved.  This function replaces them with alternatives.

    :param speech_string: The string to process
    :type speech_string: str
    :param and_word: The word that replaces &, / and \\, defaults to 'and'
    :type and_word: str
    :return: The processed SSML compliant string
    :rtype: str
    """

    logger.debug('In sanitise_speech_output()')

    for separator in ('&', '/', '\\'):
        speech_string = speech_string.replace(separator, f' {and_word} ')
    if '"' in speech_string:
        speech_string = speech_string.replace('"', '')
    if "<" in speech_string:
        speech_string = speech_string.replace('<', '')
    if ">" in speech_string:
        speech_string = speech_string.replace('>', '')

    return ' '.join(speech_string.split())


def get_speech(handler_input: HandlerInput, key: str, **values: object) -> str:
    """Build a spoken reply in the language of the request

    :param handler_input: The Amazon Alexa HandlerInput object
    :type handler_input: HandlerInput
    :param key: The name of the reply in asknavidrome.strings
    :type key: str
    :param values: Values for the placeholders in the reply, they are sanitised for SSML
    :return: The SSML compliant reply
    :rtype: str
    """

    locale = getattr(handler_input.request_envelope.request, 'locale', None)
    and_word = strings.get_text(locale, 'and')
    unknown = strings.get_text(locale, 'unknown')
    safe_values = {name: sanitise_speech_output(str(value) if value is not None and str(value).strip() else unknown, and_word)
                   for name, value in values.items()}

    return strings.get_text(locale, key, **safe_values)


def queue_worker_thread(connection: object, play_queue: object, song_id_list: list) -> None:
    """Media queue worker

    This function allows media queues to be populated in the background enabling multithreading
    and increasing skill response times.

    :param connection: A SubSonic API connection object
    :type connection: object
    :param play_queue: A MediaQueue object
    :type play_queue: object
    :param song_id_list: A list containing Navidrome song IDs
    :type song_id_list: list
    """

    logger.debug('In playlist processing thread!')
    controller.enqueue_songs(connection, play_queue, song_id_list)
    play_queue.sync()
    logger.debug('Finished playlist processing!')


def replace_queue(song_id_list: list) -> None:
    """Replace the play queue with the given songs

    The first two songs are enqueued straight away so Alexa gets an answer within its 8 second
    timeout, the rest are enqueued by a background process.

    :param song_id_list: The song IDs to play, at least one
    :type song_id_list: list
    """

    global backgroundProcess

    if backgroundProcess is not None:
        backgroundProcess.terminate()
        backgroundProcess.join()
        backgroundProcess = None

    play_queue.clear()
    controller.enqueue_songs(connection, play_queue, song_id_list[:2])

    if len(song_id_list) > 2:
        backgroundProcess = Process(target=queue_worker_thread, args=(connection, play_queue, song_id_list[2:]))
        backgroundProcess.start()


def nothing_to_play(handler_input: HandlerInput, key: str) -> Response:
    """Answer a request for a track when there is none to play

    AudioPlayer and PlaybackController requests cannot carry speech, so only intents get the reply ``key``.
    """

    if get_request_type(handler_input) == 'IntentRequest':
        handler_input.response_builder.speak(get_speech(handler_input, key))

    return handler_input.response_builder.response


def play_playlist(handler_input: HandlerInput, playlist: dict, shuffle: bool) -> Response:
    """Replace the queue with a playlist and start playing it

    :param handler_input: The Amazon Alexa HandlerInput object
    :param playlist: The playlist, as returned by getPlaylists
    :param shuffle: Play the tracks in random order
    :return: The response
    """

    name = playlist.get('name')
    song_id_list = connection.build_song_list_from_playlist(playlist['id'])

    if not song_id_list:
        text = get_speech(handler_input, 'playlist_not_found', playlist=name)
        handler_input.response_builder.speak(text).ask(text)

        return handler_input.response_builder.response

    if shuffle:
        random.shuffle(song_id_list)

    replace_queue(song_id_list)

    speech = get_speech(handler_input, 'shuffling_playlist' if shuffle else 'playing_playlist', playlist=name)
    logger.info(speech)
    card = {'title': 'AskNavidrome',
            'text': speech
            }
    track_details = play_queue.get_next_track()

    return play_track('play', speech, card, track_details, handler_input)


def suggest_playlists(handler_input: HandlerInput, spoken: str, result: name_match.NameMatch,
                      shuffle: bool) -> Response:
    """Say that no single playlist matched, reading out the tied or closest names

    With one close name the skill asks "did you mean ...?" and remembers it for AMAZON.YesIntent.
    """

    candidates = result.matches or result.suggestions

    if not candidates:
        text = get_speech(handler_input, 'playlist_not_found', playlist=spoken)
        handler_input.response_builder.speak(text).ask(text)

        return handler_input.response_builder.response

    names = [item.get('name') for item in candidates[:name_match.MAX_SUGGESTIONS]]

    if len(names) == 1:
        handler_input.attributes_manager.session_attributes[PLAYLIST_SUGGESTION] = {
            'id': candidates[0]['id'], 'shuffle': shuffle}
        text = get_speech(handler_input, 'playlist_did_you_mean', playlist=spoken, suggestion=names[0])
        reprompt = get_speech(handler_input, 'did_you_mean', suggestion=names[0])
    else:
        and_word = get_speech(handler_input, 'and')
        listed = ', '.join(names[:-1]) + f' {and_word} ' + names[-1]
        key = 'playlist_choose' if result.matches else 'playlist_suggestions'
        text = get_speech(handler_input, key, playlist=spoken, suggestions=listed, suggestion=names[0])
        reprompt = get_speech(handler_input, 'playlist_hint', suggestion=names[0])

    handler_input.response_builder.speak(text).ask(reprompt)

    return handler_input.response_builder.response


def play_track(mode: str, text: Optional[str], card_data: Optional[dict], track_details: Track,
               handler_input: HandlerInput, from_start: bool = False) -> Response:
    """Hand a track to Alexa with a stream URI built now

    Signed stream links expire, so they are made when Alexa receives them rather than when the
    track was queued. See controller.start_playback() for the other parameters.

    :param from_start: Play from the beginning instead of the stored offset
    """

    if from_start:
        track_details.offset = 0

    track_details.uri = connection.get_song_uri(track_details.id)

    return controller.start_playback(mode, text, card_data, track_details, handler_input)


def view_queue():
    """View the contents of play_queue.queue

    Creates a tabulated page containing the contents of the play_queue.queue deque.
    """

    current_track = play_queue.get_current_track()

    return render_template('table.html', title='AskNavidrome - Queued Tracks',
                           tracks=play_queue.get_current_queue(), current=current_track)


def view_history():
    """View the contents of play_queue.history

    Creates a tabulated page containing the contents of the play_queue.history deque.
    """

    current_track = play_queue.get_current_track()

    return render_template('table.html', title='AskNavidrome - Track History',
                           tracks=play_queue.get_history(), current=current_track)


def view_buffer():
    """View the contents of play_queue.buffer

    Creates a tabulated page containing the contents of the play_queue.buffer deque.
    """

    current_track = play_queue.get_current_track()

    return render_template('table.html', title='AskNavidrome - Buffered Tracks',
                           tracks=play_queue.get_buffer(), current=current_track)


def add_security_headers(response: FlaskResponse) -> FlaskResponse:
    """Add the security headers every web response carries"""

    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Content-Security-Policy'] = "frame-ancestors 'none'"
    response.headers['Referrer-Policy'] = 'no-referrer'

    return response


#: Largest request body accepted, Alexa requests are a few kilobytes
MAX_REQUEST_BYTES = 256 * 1024


class StrictSkillAdapter(SkillAdapter):
    """Refuses a body that is not an Alexa request with status 400

    The library parses the body before it checks the signature and answers 500 when parsing fails.
    """

    serializer = DefaultSerializer()

    def dispatch_request(self) -> FlaskResponse:
        if flask_request.method == 'POST':
            try:
                body = flask_request.get_data(cache=True).decode('utf-8')
                envelope = self.serializer.deserialize(payload=body, obj_type=RequestEnvelope)
            except (ValueError, SerializationException):
                envelope = None

            if not isinstance(envelope, RequestEnvelope) or envelope.request is None:
                raise BadRequest(description='The request body is not an Alexa request')

        return super().dispatch_request()


class RequestHandler(WSGIRequestHandler):
    """Drops connections that send or read nothing for two minutes, so stalled clients free their thread

    Players stop reading for a while once their buffer is full, so the limit must stay well above that.
    """

    timeout = 120


def build_skill(skill_id: Optional[str] = None, log_requests: bool = False) -> CustomSkill:
    """Create the skill with every request and exception handler registered

    :param skill_id: The Alexa skill ID requests must come from, None accepts any skill
    :type skill_id: str | None
    :param log_requests: Log every request and response
    :type log_requests: bool
    :return: The skill
    :rtype: CustomSkill
    """

    sb = SkillBuilder()

    # Set skill ID, this is available on the Alexa Developer Console
    sb.skill_id = skill_id

    # Register Intent Handlers
    sb.add_request_handler(LaunchRequestHandler())
    sb.add_request_handler(SkillEventHandler())
    sb.add_request_handler(CheckAudioInterfaceHandler())
    sb.add_request_handler(HelpHandler())
    sb.add_request_handler(NaviSonicPlayMusicByArtist())
    sb.add_request_handler(NaviSonicPlayAlbumByArtist())
    sb.add_request_handler(NaviSonicPlaySongByArtist())
    sb.add_request_handler(NaviSonicPlayPlaylist())
    sb.add_request_handler(PlaylistSuggestionHandler())
    sb.add_request_handler(NaviSonicPlayFavouriteSongs())
    sb.add_request_handler(NaviSonicPlayMusicByGenre())
    sb.add_request_handler(NaviSonicPlayMusicRandom())
    sb.add_request_handler(NaviSonicRandomiseQueue())
    sb.add_request_handler(NaviSonicSongDetails())
    sb.add_request_handler(NaviSonicStarSong())
    sb.add_request_handler(NaviSonicUnstarSong())

    # Register AutoPlayer Handlers
    sb.add_request_handler(PlaybackStartedHandler())
    sb.add_request_handler(PlaybackStoppedHandler())
    sb.add_request_handler(PlaybackNearlyFinishedHandler())
    sb.add_request_handler(PlaybackFinishedHandler())
    sb.add_request_handler(PausePlaybackHandler())
    sb.add_request_handler(NextPlaybackHandler())
    sb.add_request_handler(PreviousPlaybackHandler())
    sb.add_request_handler(ResumePlaybackHandler())
    sb.add_request_handler(PlaybackFailedEventHandler())

    sb.add_global_request_interceptor(PlaylistSuggestionInterceptor())

    # Register Exception Handlers
    sb.add_exception_handler(SystemExceptionHandler())
    sb.add_exception_handler(GeneralExceptionHandler())

    if log_requests:
        # Register Interceptors (log all requests)
        sb.add_global_request_interceptor(LoggingRequestInterceptor())
        sb.add_global_response_interceptor(LoggingResponseInterceptor())

    return sb.create()


def create_app() -> Flask:
    """Configure the web service from the environment and connect to the media server

    :return: The Flask application serving the skill
    :rtype: Flask
    :raises NameError: If a required environment variable is missing
    """

    global connection, play_queue, manager, min_song_count, navidrome_log_level

    logger.info('AskNavidrome 0.10!')
    logger.debug('Getting configuration from the environment...')

    config = load_config()
    stream_links = stream_proxy.load_stream_links(os.environ)
    debug_pages = os.environ.get('NAVI_DEBUG_PAGES', '').strip().lower() in ('1', 'true', 'yes')

    min_song_count = config['NAVI_SONG_COUNT']

    logger.debug('Configuration has been successfully loaded')

    navidrome_log_level = set_log_level()

    # Create a shareable queue than can be updated by multiple threads to enable larger playlists
    # to be returned in the back ground avoiding the Amazon 8 second timeout
    BaseManager.register('MediaQueue', queue.MediaQueue)
    manager = BaseManager()
    manager.start()
    play_queue = manager.MediaQueue()
    logger.debug('MediaQueue object created...')

    # Connect to Navidrome
    connection = api.SubsonicConnection(config['NAVI_URL'],
                                        config['NAVI_USER'],
                                        config['NAVI_PASS'],
                                        config['NAVI_PORT'],
                                        config['NAVI_API_PATH'],
                                        config['NAVI_API_VER'],
                                        stream_links)

    try:
        connection.ping()

    except Exception:
        raise RuntimeError('Could not connect to SubSonic API!')

    # Create web service
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = MAX_REQUEST_BYTES
    app.after_request(add_security_headers)

    skill = build_skill(config['NAVI_SKILL_ID'], log_requests=navidrome_log_level >= 2)
    sa = StrictSkillAdapter(skill=skill, skill_id='test', app=app)
    sa.register(app=app, route='/')

    if stream_links is not None:
        stream_proxy.register_stream_route(app, stream_links, connection.open_stream)

    # Enable queue and history diagnostics
    if navidrome_log_level == 3 and stream_links is not None and not debug_pages:
        logger.warning('NAVI_DEBUG is 3 but the /buffer, /queue and /history pages stay off while NAVI_PUBLIC_URL '
                       'is set: set NAVI_DEBUG_PAGES=true as well to enable them')

    elif navidrome_log_level == 3:
        logger.warning('AskNavidrome debugging has been enabled, this should only be used when testing!')
        logger.warning('The /buffer, /queue and /history http endpoints are available publicly!')

        app.add_url_rule('/queue', view_func=view_queue)
        app.add_url_rule('/history', view_func=view_history)
        app.add_url_rule('/buffer', view_func=view_buffer)

    logger.info('AskNavidrome Web Service is ready to start!')

    return app


def main() -> None:
    """Start the web service"""

    # One thread per request, so a long track stream never holds up the skill's replies to Alexa
    create_app().run(host='0.0.0.0', threaded=True, request_handler=RequestHandler)


# Run web app by default when file is executed.
if __name__ == '__main__':
    main()
