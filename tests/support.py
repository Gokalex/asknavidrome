"""Helpers to run the skill's request handlers against a fake Subsonic server"""

import copy
import json
import logging
import os
import socket
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'skill'))

_real_connect = socket.socket.connect


def _refuse_network(sock, address):
    if sock.family in (socket.AF_INET, socket.AF_INET6):
        raise RuntimeError(f'Tests must not use the network (tried {address})')
    return _real_connect(sock, address)


socket.socket.connect = _refuse_network

import app  # noqa: E402
import asknavidrome.subsonic_api as api  # noqa: E402
from asknavidrome.media_queue import MediaQueue  # noqa: E402
from ask_sdk_core.serialize import DefaultSerializer  # noqa: E402
from ask_sdk_model import RequestEnvelope  # noqa: E402

SKILL_ID = 'amzn1.ask.skill.00000000-0000-0000-0000-000000000000'

SONGS = {
    's1': {'title': 'Opening Song', 'artist': 'The Testers', 'artistId': 'ar1', 'album': 'First Light', 'albumId': 'al1'},
    's2': {'title': 'Second Song', 'artist': 'The Testers', 'artistId': 'ar1', 'album': 'First Light', 'albumId': 'al1'},
    's3': {'title': 'Third Song', 'artist': 'The Testers', 'artistId': 'ar1', 'album': 'Second Wind', 'albumId': 'al2'},
    's4': {'title': 'Salty Tune', 'artist': 'Salt & Pepper', 'artistId': 'ar2', 'album': 'Seasoning', 'albumId': 'al3'},
    's5': {'title': 'Peppery Tune', 'artist': 'Salt & Pepper', 'artistId': 'ar2', 'album': 'Seasoning', 'albumId': 'al3'},
}

ARTISTS = {'ar1': 'The Testers', 'ar2': 'Salt & Pepper'}
ALBUMS = {'al1': 'First Light', 'al2': 'Second Wind', 'al3': 'Seasoning'}
PLAYLISTS = {'pl1': ('Rock Songs', ['s1', 's4', 's2'])}
STARRED = ['s3', 's5']
GENRES = {'Rock': ['s1', 's2', 's3']}


def _song(song_id):
    return dict(SONGS[song_id], id=song_id, track=1, year=2000, genre='Rock', duration=180, bitRate=320)


def _album(album_id):
    songs = [song_id for song_id, song in SONGS.items() if song['albumId'] == album_id]
    return {'id': album_id, 'name': ALBUMS[album_id], 'songCount': len(songs)}


class FakeLibsonic:
    """Stands in for libsonic.Connection with a small fixed library"""

    def __init__(self):
        self.starred = []
        self.unstarred = []
        self.scrobbled = []

    def _getRequest(self, view):
        return view

    def _doInfoReq(self, request):
        return {'status': 'ok'}

    def getPlaylists(self):
        return {'playlists': {'playlist': [{'id': pid, 'name': name} for pid, (name, _) in PLAYLISTS.items()]}}

    def getPlaylist(self, playlist_id):
        return {'playlist': {'entry': [{'id': song_id} for song_id in PLAYLISTS[playlist_id][1]]}}

    def search3(self, term):
        term = term.lower()
        return {'searchResult3': {
            'artist': [{'id': aid, 'name': name} for aid, name in ARTISTS.items() if term in name.lower()],
            'album': [_album(aid) for aid, name in ALBUMS.items() if term in name.lower()],
            'song': [_song(sid) for sid, song in SONGS.items() if term in song['title'].lower()],
        }}

    def getArtist(self, artist_id):
        album_ids = sorted({song['albumId'] for song in SONGS.values() if song['artistId'] == artist_id})
        return {'artist': {'id': artist_id, 'album': [_album(aid) for aid in album_ids]}}

    def getAlbum(self, album_id):
        return {'album': {'song': [_song(sid) for sid, song in SONGS.items() if song['albumId'] == album_id]}}

    def getSong(self, song_id):
        return {'song': _song(song_id)}

    def getStarred2(self):
        return {'starred2': {'song': [_song(sid) for sid in STARRED]}}

    def getSongsByGenre(self, genre, count):
        return {'songsByGenre': {'song': [_song(sid) for sid in GENRES.get(genre, [])]}}

    def getRandomSongs(self, count):
        return {'randomSongs': {'song': [_song(sid) for sid in SONGS]}}

    def star(self, songs, albums, artists):
        self.starred.append(copy.copy(songs))

    def unstar(self, songs, albums, artists):
        self.unstarred.append(copy.copy(songs))

    def scrobble(self, song_id, submission, time):
        self.scrobbled.append(song_id)


class InlineProcess:
    """Runs the background queue worker synchronously instead of in a new process"""

    def __init__(self, target, args):
        self.target = target
        self.args = args

    def start(self):
        self.target(*self.args)

    def terminate(self):
        pass

    def join(self):
        pass


SubsonicConnection = api.SubsonicConnection


def make_connection():
    connection = SubsonicConnection('https://music.example.test', 'listener', 'secret', 443, '/rest', '1.16.1')
    connection.conn = FakeLibsonic()
    return connection


def slot(name, value):
    return {'name': name, 'value': value, 'confirmationStatus': 'NONE',
            'slotValue': {'type': 'Simple', 'value': value}}


def envelope(request_type='IntentRequest', intent=None, slots=None, locale='en-US', audio_player=True,
             session_attributes=None):
    request = {
        'type': request_type,
        'requestId': 'amzn1.echo-api.request.test',
        'timestamp': '2026-12-11T10:00:00Z',
        'locale': locale,
    }
    if intent is not None:
        request['intent'] = {
            'name': intent,
            'confirmationStatus': 'NONE',
            'slots': {name: slot(name, value) for name, value in (slots or {}).items()},
        }

    return {
        'version': '1.0',
        'session': {
            'new': session_attributes is None,
            'attributes': session_attributes or {},
            'sessionId': 'amzn1.echo-api.session.test',
            'application': {'applicationId': SKILL_ID},
            'user': {'userId': 'amzn1.ask.account.test'},
        },
        'context': {
            'System': {
                'application': {'applicationId': SKILL_ID},
                'user': {'userId': 'amzn1.ask.account.test'},
                'device': {
                    'deviceId': 'amzn1.ask.device.test',
                    'supportedInterfaces': {'AudioPlayer': {}} if audio_player else {},
                },
                'apiEndpoint': 'https://api.amazonalexa.example.test',
            },
        },
        'request': request,
    }


class SkillTestCase(unittest.TestCase):
    """Runs request envelopes through the real skill with a fake media server"""

    serializer = DefaultSerializer()

    @classmethod
    def setUpClass(cls):
        cls.skill = app.build_skill(SKILL_ID)

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

        self.connection = make_connection()
        self.play_queue = MediaQueue()
        patcher = mock.patch.multiple(app, connection=self.connection, play_queue=self.play_queue,
                                      min_song_count=50, backgroundProcess=None, Process=InlineProcess)
        patcher.start()
        self.addCleanup(patcher.stop)

    def invoke(self, **kwargs):
        return self.invoke_envelope(**kwargs)['response']

    def invoke_envelope(self, **kwargs):
        request = self.serializer.deserialize(json.dumps(envelope(**kwargs)), RequestEnvelope)
        response = self.skill.invoke(request_envelope=request, context=None)
        return self.serializer.serialize(response)

    def speech(self, response):
        return response['outputSpeech']['ssml']

    def play_directive(self, response):
        directives = [d for d in response.get('directives', []) if d['type'] == 'AudioPlayer.Play']
        self.assertEqual(len(directives), 1, response)
        return directives[0]
