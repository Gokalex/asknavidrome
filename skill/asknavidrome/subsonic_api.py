from hashlib import md5
from typing import Optional, Union
import logging
import random
import secrets

import libsonic
import requests

from . import name_match
from .stream_proxy import StreamLinks

#: Seconds to wait for the media server to accept a connection, and then for each read
STREAM_TIMEOUT = (5, 30)


class SubsonicConnection:
    """Class with methods to interact with Subsonic API compatible media servers
    """

    def __init__(self, server_url: str, user: str, passwd: str, port: int, api_location: str, api_version: str,
                 stream_links: Optional[StreamLinks] = None) -> None:
        """
        :param str server_url: The URL of the Subsonic API compatible media server
        :param str user: Username to authenticate against the API
        :param str passwd: Password to authenticate against the API
        :param int port: Port the Subsonic compatible server is listening on
        :param str api_location: Path to the API, this is appended to server_url
        :param str api_version: The version of the Subsonic API that is in use
        :param StreamLinks | None stream_links: Hand Alexa signed links to the skill instead of media server URLs
        :return: None
        """

        self.logger = logging.getLogger(__name__)

        self.server_url = server_url
        self.user = user
        self.passwd = passwd
        self.port = port
        self.api_location = api_location
        self.api_version = api_version
        self.stream_links = stream_links

        self.conn = libsonic.Connection(self.server_url,
                                        self.user,
                                        self.passwd,
                                        self.port,
                                        self.api_location,
                                        'AskNavidrome',
                                        self.api_version,
                                        False)

        self.logger.debug('Connecting to Navidrome.....')

    def ping(self) -> bool:
        """Ping a Subsonic API server

        Verify the connection to a Subsonic compatible API server
        is working.  Enhanced logging has been added to examine the
        HTTP response returned from the server to assist with troubleshooting
        connection issues.

        :return: True if the connection works, False if it does not
        :rtype: bool
        """

        self.logger.debug('In function ping()')
        http_request = self.conn._getRequest('ping.view')
        try:
            http_request_result = self.conn._doInfoReq(http_request)
        except Exception as e:
            self.logger.error('Failed to connect to Navidrome: %s', e, exc_info=True)
            return False

        self.logger.debug('ping() response from server: %s', http_request_result)
        status = http_request_result.get('status')
        if status == 'ok':
            self.logger.info('Successfully connected to Navidrome')
            return True
        elif status == 'failed':
            err = http_request_result.get('error', {})
            self.logger.error('Failed to connect to Navidrome: code=%s msg=%s',
                              err.get('code'), err.get('message'))
            return False
        else:
            self.logger.error('Unexpected error when connecting to Navidrome: %r', status)
            return False

    def scrobble(self, track_id: str, time: int) -> None:
        """Scrobble the given track

        :param str track_id: The ID of the track to scrobble
        :param int time: UNIX timestamp of track play time
        :return: None
        """
        self.logger.debug('In function scrobble()')

        self.conn.scrobble(track_id, True, time)

        return None

    def get_playlists(self) -> 'list[dict]':
        """Get the playlists the user can play

        :return: The playlists, each with at least an id and a name
        :rtype: list of dict
        """

        self.logger.debug('In function get_playlists()')

        playlists = (self.conn.getPlaylists().get('playlists') or {}).get('playlist') or []

        return [item for item in playlists if isinstance(item, dict) and item.get('id') and item.get('name')]

    def search_playlist(self, term: str) -> name_match.NameMatch:
        """Find the playlists whose names match the spoken term

        :param str term: The spoken name of the playlist
        :return: The matching playlists, or close names to suggest when nothing matches
        :rtype: NameMatch
        """

        self.logger.debug('In function search_playlist()')

        result = name_match.match_name(term, self.get_playlists(), lambda item: item.get('name'))

        self.logger.debug(f'Searching playlists for term: {term} found {len(result.matches)} matches '
                          f'and {len(result.suggestions)} suggestions')

        return result

    def _search(self, term: str, kind: str) -> list:
        """Search the media server and return one kind of result

        :param str term: The search term
        :param str kind: artist, album or song
        :return: The matching entries, closest names first, empty if there are none
        :rtype: list
        """

        results = (self.conn.search3(term) or {}).get('searchResult3') or {}
        name_key = 'title' if kind == 'song' else 'name'

        entries = [item for item in results.get(kind) or [] if isinstance(item, dict)]

        return name_match.rank(term, entries, lambda item: item.get(name_key))

    def search_artist(self, term: str) -> Union[dict, None]:
        """Search the media server for the given artist

        :param str term: The name of the artist
        :return: A dictionary of artists or None if no results are found
        :rtype: dict | None
        """

        self.logger.debug('In function search_artist()')

        results = self._search(term, 'artist')
        result_count = len(results)

        self.logger.debug(f'Searching artists for term: {term} found {result_count} entries.')

        return results or None

    def search_album(self, term: str) -> Union[dict, None]:
        """Search the media server for the given album

        :param str term: The name of the album
        :return: A dictionary of albums or None if no results are found
        :rtype: dict | None
        """

        self.logger.debug('In function search_album()')

        results = self._search(term, 'album')
        result_count = len(results)

        self.logger.debug(f'Searching albums for term: {term} found {result_count} entries.')

        return results or None

    def search_song(self, term: str) -> Union[dict, None]:
        """Search the media server for the given song

        :param str term: The name of the song
        :return: A dictionary of songs or None if no results are found
        :rtype: dict | None
        """

        self.logger.debug('In function search_song()')

        results = self._search(term, 'song')
        result_count = len(results)

        self.logger.debug(f'Searching songs for term: {term}, found {result_count} entries.')

        return results or None

    def albums_by_artist(self, id: str) -> 'list[dict]':
        """Get the albums for a given artist

        :param str id: The artist ID
        :return: A list of albums
        :rtype: list of dict
        """

        self.logger.debug('In function albums_by_artist()')

        result_dict = self.conn.getArtist(id)
        album_list = (result_dict.get('artist') or {}).get('album') or []

        # Shuffle the album list to keep generic requests fresh
        random.shuffle(album_list)

        return album_list

    def build_song_list_from_albums(self, albums: 'list[dict]', length: int) -> list:
        """Get a list of songs from given albums

        Build a list of songs from the given albums, keep adding tracks
        until song_count is greater than of equal to length

        :param list[dict] albums: A list of dictionaries containing album information
        :param int length: The minimum number of songs that should be returned, if -1 there is no limit
        :return: A list of song IDs
        :rtype: list
        """

        self.logger.debug('In function build_song_list_from_albums()')

        song_id_list = []

        if length != -1:
            song_count = 0
            album_id_list = []

            # The list of songs should be limited by length
            for album in albums:
                if song_count < int(length):
                    # We need more songs
                    album_id_list.append(album.get('id'))
                    song_count = song_count + (album.get('songCount') or 0)
                else:
                    # We have enough songs, stop iterating
                    break
        else:
            # The list of songs should not be limited
            album_id_list = [album.get('id') for album in albums]

        # Get a song listing for each album
        for album_id in album_id_list:
            album_details = self.conn.getAlbum(album_id)

            for song_detail in (album_details.get('album') or {}).get('song') or []:
                # Capture the song ID
                song_id_list.append(song_detail.get('id'))

        return song_id_list

    def build_song_list_from_playlist(self, id: str) -> list:
        """Build a list of songs from a given playlist

        :param str id: The playlist ID
        :return: A list of song IDs
        :rtype: list
        """

        self.logger.debug('In function build_song_list_from_playlist()')

        song_id_list = []
        playlist_details = self.conn.getPlaylist(id)

        entries = (playlist_details.get('playlist') or {}).get('entry') or []
        song_id_list = [song_detail.get('id') for song_detail in entries]

        return song_id_list

    def build_song_list_from_favourites(self) -> Union[list, None]:
        """Build a shuffled list favourite songs

        :return: A list of song IDs or None if no favourite tracks are found.
        :rtype: list | None
        """

        self.logger.debug('In function build_song_list_from_favourites()')

        favourite_songs = (self.conn.getStarred2().get('starred2') or {}).get('song') or []

        if len(favourite_songs) > 0:
            song_id_list = [song.get('id') for song in favourite_songs]

            return song_id_list

        else:
            return None

    def build_song_list_from_genre(self, genre: str, count: int) -> Union[list, None]:
        """Build a shuffled list songs of songs from the given genre.

        :param str genre: The genre, acceptable values are with the getGenres Subsonic API call.
        :param int count: The number of songs to return
        :return: A list of song IDs or None if no tracks are found.
        :rtype: list | None
        """

        self.logger.debug('In function build_song_list_from_genre()')

        # Note the use of title() to capitalise the first letter of each word in the genre
        # without this the genres do not match the strings returned by the API.
        self.logger.debug(f'Searching for {genre.title()} music')
        songs_from_genre = (self.conn.getSongsByGenre(genre.title(), count).get('songsByGenre') or {}).get('song') or []

        if len(songs_from_genre) > 0:
            song_id_list = [song.get('id') for song in songs_from_genre]

            return song_id_list

        else:
            return None

    def build_random_song_list(self, count: int) -> Union[list, None]:
        """Build a shuffled list of random songs

        :param int count: The number of songs to return
        :return: A list of song IDs or None if no tracks are found.
        :rtype: list | None
        """

        self.logger.debug('In function build_random_song_list()')
        random_songs = (self.conn.getRandomSongs(count).get('randomSongs') or {}).get('song') or []

        if len(random_songs) > 0:
            song_id_list = [song.get('id') for song in random_songs]

            return song_id_list

        else:
            return None

    def get_song_details(self, id: str) -> dict:
        """Get details about a given song ID

        :param str id: A song ID
        :return: A dictionary of details about the given song.
        :rtype: dict
        """

        self.logger.debug('In function get_song_details()')

        song_details = self.conn.getSong(id)

        return song_details

    def get_song_uri(self, id: str) -> str:
        """Create a URI for a given song

        Creates a URI for the song represented by the given ID.  With stream links this is a signed
        link to the skill, otherwise a media server URI with the authentication details embedded.

        :param str id: A song ID
        :return: A properly formatted URI
        :rtype: str
        """

        self.logger.debug('In function get_song_uri()')

        if self.stream_links is not None:
            return self.stream_links.url_for(str(id))

        salt = secrets.token_hex(16)
        auth_token = md5(self.passwd.encode() + salt.encode())

        # This creates a multiline f string, uri contains a single line with both
        # f strings.
        uri = (
            f'{self.server_url}:{self.port}{self.api_location}/stream.view?f=json&v={self.api_version}&c=AskNavidrome&u='
            f'{self.user}&s={salt}&t={auth_token.hexdigest()}&id={id}'
        )

        return uri

    def open_stream(self, id: str, byte_range: Optional[str] = None) -> requests.Response:
        """Start streaming a song from the media server

        :param str id: A song ID
        :param str | None byte_range: A Range header value to pass on
        :return: The unread response, the caller must close it
        :rtype: requests.Response
        :raises requests.RequestException: If the media server cannot be reached
        """

        salt = secrets.token_hex(16)
        params = {
            'u': self.user,
            't': md5(self.passwd.encode() + salt.encode()).hexdigest(),
            's': salt,
            'v': self.api_version,
            'c': 'AskNavidrome',
            'id': id,
        }
        headers = {'Accept-Encoding': 'identity'}
        if byte_range:
            headers['Range'] = byte_range

        return requests.get(f'{self.server_url}:{self.port}{self.api_location}/stream.view', params=params,
                            headers=headers, stream=True, timeout=STREAM_TIMEOUT, allow_redirects=False)

    def star_entry(self, id: str, mode: str) -> None:
        """Add a star to the given entity

        :param str id: The Navidrome ID of the entity.
        :param str mode: The type of entity, must be song, artist or album
        :return: None.
        """

        # Convert id to list
        id_list = [id]

        if mode == 'song':
            self.conn.star(id_list, None, None)

            return None
        elif mode == 'album':
            self.conn.star(None, id_list, None)

            return None
        elif mode == 'artist':
            self.conn.star(None, None, id_list)

            return None

    def unstar_entry(self, id: str, mode: str) -> None:
        """Remove a star from the given entity

        :param str id: The Navidrome ID of the entity.
        :param str mode: The type of entity, must be song, artist or album
        :return: None.
        """

        # Convert id to list
        id_list = [id]

        if mode == 'song':
            self.conn.unstar(id_list, None, None)

            return None
        elif mode == 'album':
            self.conn.unstar(None, id_list, None)

            return None
        elif mode == 'artist':
            self.conn.unstar(None, None, id_list)

            return None
