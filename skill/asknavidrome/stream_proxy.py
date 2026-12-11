"""Signed stream links and the route that serves them from the media server"""

import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
from typing import Callable, Mapping, Optional
from urllib.parse import urlsplit

import requests
from flask import Flask, Response, request

logger = logging.getLogger(__name__)

#: How long a stream link stays valid, in seconds
LINK_LIFETIME = 24 * 60 * 60

#: Streams served at the same time, each one holds a thread and a media server connection
MAX_STREAMS = 8

#: Track IDs accepted in stream links: Navidrome, Airsonic and gonic IDs all fit
TRACK_ID = re.compile(r'[A-Za-z0-9_-]{1,100}')

_EXPIRY = re.compile(r'[0-9]{1,12}')
_SIGNATURE = re.compile(r'[0-9a-f]{64}')
_RANGE = re.compile(r'bytes=(?:([0-9]{1,15})-([0-9]{0,15})|-([0-9]{1,15}))')
_MIN_SECRET_LENGTH = 32
# Small reads: urllib3 waits for a full chunk, and transcoded streams arrive at playback speed
_CHUNK_SIZE = 16 * 1024
_FORWARDED_HEADERS = ('Content-Type', 'Content-Length', 'Content-Range', 'Accept-Ranges', 'Content-Encoding')


class StreamLinks:
    """Builds and checks the signed links Alexa uses to fetch tracks"""

    def __init__(self, public_url: str, secret: bytes, lifetime: int = LINK_LIFETIME,
                 clock: Callable[[], float] = time.time) -> None:
        """
        :param str public_url: The public HTTPS base URL of the skill, without a trailing slash
        :param bytes secret: The key used to sign links
        :param int lifetime: How long a link stays valid, in seconds
        :param clock: Returns the current UNIX time
        """

        self.public_url = public_url
        self._secret = secret
        self.lifetime = lifetime
        self.clock = clock

    def __repr__(self) -> str:
        return f'StreamLinks({self.public_url!r})'

    def _sign(self, track_id: str, expires: str) -> str:
        return hmac.new(self._secret, f'{track_id}:{expires}'.encode(), hashlib.sha256).hexdigest()

    def url_for(self, track_id: str) -> str:
        """Build a signed link to the given track

        :param str track_id: The track ID
        :return: The signed link
        :rtype: str
        :raises ValueError: If the track ID is not in the accepted format
        """

        if not isinstance(track_id, str) or not TRACK_ID.fullmatch(track_id):
            raise ValueError('Track ID not in the accepted format')

        expires = str(int(self.clock()) + self.lifetime)

        return f'{self.public_url}/stream/{track_id}?exp={expires}&sig={self._sign(track_id, expires)}'

    def is_valid(self, track_id: str, expires: str, signature: str) -> bool:
        """Check a link's track ID, expiry time and signature

        :param str track_id: The track ID from the link
        :param str expires: The exp value from the link
        :param str signature: The sig value from the link
        :return: True if the link was signed with our secret and has not expired
        :rtype: bool
        """

        if not (TRACK_ID.fullmatch(track_id) and _EXPIRY.fullmatch(expires) and _SIGNATURE.fullmatch(signature)):
            return False

        if int(expires) < self.clock():
            return False

        return hmac.compare_digest(self._sign(track_id, expires), signature)


def load_stream_links(environ: Mapping[str, str]) -> Optional[StreamLinks]:
    """Read the stream proxy settings

    :param environ: The environment to read
    :return: The stream links, or None when NAVI_PUBLIC_URL is not set
    :rtype: StreamLinks | None
    :raises ValueError: If a setting is not valid
    """

    public_url = environ.get('NAVI_PUBLIC_URL', '').strip()

    if not public_url:
        logger.info('NAVI_PUBLIC_URL is not set, Alexa will fetch tracks from the media server directly')
        return None

    parts = urlsplit(public_url)
    try:
        port = parts.port
    except ValueError:
        port = -1

    # Alexa only plays streams from HTTPS URLs on the default port
    if parts.scheme != 'https' or not parts.hostname or port not in (None, 443) or '?' in public_url \
            or '#' in public_url or '@' in parts.netloc:
        raise ValueError('NAVI_PUBLIC_URL must be an https:// URL on port 443 with no query, fragment or credentials')

    public_url = public_url.rstrip('/')

    secret = environ.get('NAVI_STREAM_SECRET', '')
    if secret:
        if len(secret) < _MIN_SECRET_LENGTH:
            raise ValueError(f'NAVI_STREAM_SECRET must be at least {_MIN_SECRET_LENGTH} characters long')
        key = secret.encode()
    else:
        key = secrets.token_bytes(32)
        logger.warning('NAVI_STREAM_SECRET is not set: using a random one, stream links stop working on restart')

    logger.info(f'Streaming tracks through {public_url}/stream/')

    return StreamLinks(public_url, key)


def safe_range(value: Optional[str]) -> Optional[str]:
    """Return a single byte range from a Range header, or None to ignore the header

    :param str | None value: The Range header sent by the client
    :return: The normalised range, or None if the header is missing or not a single valid byte range
    :rtype: str | None
    """

    if not value or len(value) > 64:
        return None

    match = _RANGE.fullmatch(value.strip())
    if not match:
        return None

    first, last, suffix = match.groups()
    if suffix is not None:
        return f'bytes=-{int(suffix)}'

    if last and int(last) < int(first):
        return None

    return f'bytes={int(first)}-{int(last) if last else ""}'


def _is_audio(content_type: str) -> bool:
    media_type = content_type.split(';')[0].strip().lower()
    return media_type.startswith('audio/') or media_type in ('application/ogg', 'application/octet-stream')


def register_stream_route(app: Flask, links: StreamLinks, open_stream: Callable[..., requests.Response],
                          max_streams: int = MAX_STREAMS) -> None:
    """Serve signed links at /stream/<track id>

    :param Flask app: The Flask application
    :param StreamLinks links: Checks the links
    :param open_stream: Opens a track on the media server, called with the track ID and the range to request
    :param int max_streams: Streams served at the same time, more get status 503
    """

    slots = threading.BoundedSemaphore(max_streams)

    def stream(track_id: str) -> Response:
        if not links.is_valid(track_id, request.args.get('exp', ''), request.args.get('sig', '')):
            logger.debug('Refused a stream request with an invalid or expired link')
            response = Response('Forbidden\n', status=403, mimetype='text/plain')

        elif not slots.acquire(blocking=False):
            logger.warning(f'Refused a stream request: {max_streams} streams are already playing')
            response = Response('Service Unavailable\n', status=503, mimetype='text/plain', headers={'Retry-After': '5'})

        else:
            try:
                response = relay(track_id)
            except BaseException:
                slots.release()
                raise

            response.call_on_close(slots.release)

        response.headers['Cache-Control'] = 'no-store'

        return response

    def relay(track_id: str) -> Response:
        try:
            upstream = open_stream(track_id, safe_range(request.headers.get('Range')))
        except requests.RequestException as error:
            # The exception text can contain the media server URL with its credentials
            logger.error(f'Could not reach the media server for track {track_id}: {type(error).__name__}')
            return Response('Bad Gateway\n', status=502, mimetype='text/plain')

        status = upstream.status_code
        content_type = upstream.headers.get('Content-Type', '')

        if status not in (200, 206, 416) or (status != 416 and not _is_audio(content_type)):
            # Subsonic servers report API errors as XML or JSON, often with status 200
            logger.error(f'The media server refused track {track_id}: status {status}, type {content_type[:50]!r}')
            upstream.close()
            return Response('Bad Gateway\n', status=502, mimetype='text/plain')

        headers = {name: upstream.headers[name] for name in _FORWARDED_HEADERS if name in upstream.headers}

        if status == 416:
            upstream.close()
            headers.pop('Content-Length', None)
            return Response(status=416, headers=headers)

        # Not direct_passthrough: Werkzeug only runs call_on_close for wrapped bodies
        response = Response(upstream.raw.stream(_CHUNK_SIZE, decode_content=False), status=status, headers=headers)
        response.call_on_close(upstream.close)

        return response

    app.add_url_rule('/stream/<track_id>', endpoint='stream', view_func=stream, methods=['GET'])
