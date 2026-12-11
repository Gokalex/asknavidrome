"""Spoken replies for every supported language

Templates are plain text that is already safe inside SSML.  Values filled in
at runtime (slot values, track details) must be sanitised before formatting.
"""

from typing import Optional

DEFAULT_LANGUAGE = 'en'

STRINGS = {
    'en': {
        'and': 'and',
        'unknown': 'unknown',
        'launch': 'Ready!',
        'help': 'AskNavidrome lets you interact with media servers that offer a Subsonic compatible A.P.I.',
        'device_not_supported': 'This device is not supported',
        'not_understood': "Sorry, I didn't get that. Can you please say it again!!",
        'artist_not_found': "I couldn't find the artist {artist} in the collection.",
        'playing_artist': 'Playing music by: {artist}',
        'album_by_artist_not_found': "I couldn't find an album called {album} by {artist} in the collection.",
        'playing_album_by_artist': 'Playing {album} by: {artist}',
        'album_not_found': "I couldn't find the album {album} in the collection.",
        'playing_album': 'Playing {album}',
        'song_not_found': "I couldn't find a song called {song} by {artist} in the collection.",
        'playing_song': 'Playing {song} by {artist}',
        'playlist_not_found': "I couldn't find the playlist {playlist} in the collection.",
        'playing_playlist': 'Playing playlist {playlist}',
        'genre_not_found': "I couldn't find any {genre} songs in the collection.",
        'playing_genre': 'Playing {genre} music',
        'no_songs': "I couldn't find any songs in the collection.",
        'playing_random': 'Playing random music',
        'no_favourites': "You don't have any favourite songs in the collection.",
        'playing_favourites': 'Playing your favourite tracks.',
        'song_details': 'This is {title} by {artist}, from the album {album}',
    },
    'it': {
        'and': 'e',
        'unknown': 'sconosciuto',
        'launch': 'Eccomi! Cosa vuoi ascoltare?',
        'help': 'Con AskNavidrome ascolti la musica del tuo server compatibile con Subsonic, come Navidrome.',
        'device_not_supported': 'Questo dispositivo non può riprodurre musica con questa skill.',
        'not_understood': 'Scusa, non ho capito. Puoi ripetere?',
        'artist_not_found': "Non trovo l'artista {artist} nella tua raccolta.",
        'playing_artist': "Ecco un po' di musica di {artist}.",
        'album_by_artist_not_found': "Non trovo l'album {album} di {artist} nella tua raccolta.",
        'playing_album_by_artist': "Ecco l'album {album} di {artist}.",
        'album_not_found': "Non trovo l'album {album} nella tua raccolta.",
        'playing_album': "Ecco l'album {album}.",
        'song_not_found': 'Non trovo il brano {song} di {artist} nella tua raccolta.',
        'playing_song': 'Ecco {song} di {artist}.',
        'playlist_not_found': 'Non trovo la playlist {playlist} nella tua raccolta.',
        'playing_playlist': 'Metto la playlist {playlist}.',
        'genre_not_found': 'Non trovo brani di genere {genre} nella tua raccolta.',
        'playing_genre': "Ecco un po' di {genre}.",
        'no_songs': 'Non trovo nessun brano nella tua raccolta.',
        'playing_random': "Metto un po' di musica a caso.",
        'no_favourites': 'Non hai ancora brani preferiti.',
        'playing_favourites': 'Ecco i tuoi brani preferiti.',
        'song_details': "Questo è {title} di {artist}, dall'album {album}.",
    },
}


def language_for(locale: Optional[str]) -> str:
    """Return the language of the replies for an Alexa locale such as it-IT

    :param locale: The locale of the request, may be None
    :return: A key of STRINGS
    :rtype: str
    """

    if locale and locale.split('-')[0].lower() == 'it':
        return 'it'

    return DEFAULT_LANGUAGE


def get_text(locale: Optional[str], key: str, **values: str) -> str:
    """Return the reply ``key`` in the language of ``locale``

    :param locale: The locale of the request, may be None
    :param key: The name of the reply
    :param values: Values for the placeholders in the reply, already sanitised
    :return: The reply text
    :rtype: str
    """

    return STRINGS[language_for(locale)][key].format(**values)
