# AskNavidrome

[![Documentation Generator](https://github.com/rosskouk/asknavidrome/actions/workflows/build_sphinx_docs.yml/badge.svg?branch=main)](https://github.com/rosskouk/asknavidrome/actions/workflows/build_sphinx_docs.yml) [![Docker Container](https://github.com/rosskouk/asknavidrome/actions/workflows/build_image.yml/badge.svg)](https://github.com/rosskouk/asknavidrome/actions/workflows/build_image.yml)


**AskNavidrome** is an Alexa skill which allows you to play music hosted on a SubSonic API compatible media server, like Navidrome.

You can stream your own music collection to your Echo devices without the restrictions you would normally face with regular 
streaming services like Amazon Music or Spotify.  AskNavidrome allows you to:

- Skip backwards and forwards in your current queue or playlist without limitation.
- Avoid paying subscription costs.
- Avoid being forced to listen to adverts at regular intervals.
- Actually use the music collection you have already paid for!
- Run the service on a PC directly or inside a Docker container.

See the full documentation [here](https://rosskouk.github.io/asknavidrome)

## Languages

The skill answers in Italian on Echo devices set to an Italian locale (`it-*`) and in English everywhere else. The
interaction models are in the [models](models) folder, one per locale: `en-US.json`, `en-GB.json` and `it-IT.json`.

To add a locale to your skill in the Alexa developer console:

1. Pick the language from the drop-down at the top of the console, or add it with *Language settings* (do not sync it
   to the primary locale).
2. Open *Interaction Model*, then *JSON Editor*, and replace the content with the file for that locale, for example
   `models/it-IT.json`.
3. Set your own invocation name under *Invocations*. The models ship with the placeholder `navisonic`; each
   installation picks its own, and it can differ between locales.
4. Save and build the model.

Every locale shares the same endpoint, so one web service serves all your devices. The spoken replies are in
`skill/asknavidrome/strings.py`.

## Asking for playlists by name

The playlist name is free text (an `AMAZON.SearchQuery` slot), so the model does not need a list of your playlists.
Create or rename a playlist in Navidrome and you can ask for it straight away. The skill compares what Alexa heard
with the names of your Navidrome playlists and plays the closest one.

| Italian | English |
|---|---|
| metti la playlist anni ottanta | play the playlist road trip |
| riproduci la mia playlist musica per lavorare | play my road trip playlist |
| fammi sentire la playlist chiamata cafe del mar | play the playlist called cafe del mar |
| mescola la playlist rock italiano | shuffle my rock classics playlist |
| metti la playlist estate in ordine casuale | play the playlist summer hits on shuffle |

The *mescola* and *shuffle* phrases play the playlist in random order. The full list of phrases is in the models.

Before comparing, the skill drops from both the spoken text and the playlist names:

- upper and lower case, accents and punctuation (`L'estate più calda` and "l'estate piu calda" are the same name);
- articles, possessives and the word "playlist", in Italian and English (*la*, *il*, *mia*, *the*, *my*...), unless
  the name has no other words;
- the difference between digits and number words from 0 to 99, in Italian and English, so `Rock anni 80` matches
  "rock anni ottanta" and `Top 20` matches "top twenty".

The two names are then compared letter by letter, which tolerates small speech recognition errors, words run
together ("chillout" for `Chill Out`) and a different word order. Each playlist gets a score from 0 to 1:

- a name with the same words plays at once. If several names have the same words, the one that also has the same
  articles wins ("l'estate" picks `L'estate` over `Estate`); names that still sound the same play the first one;
- otherwise the best name plays if it scores at least 0.85 and no other name is within 0.02 of it. A name never
  plays this way when it is shorter than 6 letters, has other numbers or has words you did not say: "rock" does not
  start `Rocky`, "anni novanta" does not start `Anni 80`, and "greatest hits" does not start `Greatest Hits II`;
- names that tie above 0.85 are read out, up to three, with an example of what to say next ("play the playlist
  ...", because the name alone is not enough for Alexa);
- otherwise names scoring at least 0.6 are offered, names with every word you said first: with one name Alexa
  asks "did you mean ...?" and plays it if you say yes; with more names it reads up to three of them.

Words after the name that ask for random order ("on shuffle", "shuffled", "in ordine casuale", "in modalità
casuale") are removed before matching, and the playlist is shuffled.

If nothing comes close, Alexa says it could not find the playlist. The thresholds are in
`skill/asknavidrome/name_match.py`. Artist, album and song requests use the same comparison to put the closest of
Navidrome's search results first, and an album asked for together with its artist is picked the same way among that
artist's albums.

## Keeping Navidrome private behind a reverse proxy

By default the skill gives Alexa a Navidrome `stream.view` URL for every track. That URL carries the Navidrome user's
token, which works for the whole Subsonic API, and Amazon's servers fetch the audio from it, so Navidrome has to be
reachable from the internet.

Set `NAVI_PUBLIC_URL` and the skill streams the tracks itself. Alexa gets a link like
`https://skill.example.test/stream/<track id>?exp=<unix time>&sig=<signature>`, and the skill fetches the audio from
Navidrome on your network with its own credentials. Navidrome can then stay on the LAN; only the skill needs a public
HTTPS address with a certificate from a public authority (Alexa refuses self-signed certificates for audio).

| Setting | Required | Description |
|---|---|---|
| `NAVI_PUBLIC_URL` | No | The public HTTPS base URL of the skill, on port 443 (the only port Alexa streams from), for example `https://skill.example.test` or `https://example.test/alexa`. When it is not set the skill works as before. |
| `NAVI_STREAM_SECRET` | No | The key that signs stream links, at least 32 characters. Generate one with `openssl rand -hex 32`. Without it the skill makes a random key at every start, logs a warning, and the links Alexa already holds stop working after a restart. |
| `NAVI_DEBUG_PAGES` | No | Set to `true` to keep the `/queue`, `/history` and `/buffer` pages of `NAVI_DEBUG=3` while `NAVI_PUBLIC_URL` is set. Off by default, because those pages have no login and show what is playing and queued. |

A stream link checks the track ID, its expiry time and its HMAC-SHA256 signature before anything is asked of
Navidrome. Links last 24 hours. Every link is signed when it is handed to Alexa (play, next, previous, resume and the
next track queued near the end of the current one), so the time only has to cover a single track: Alexa may queue the
next track while the current one still has a long way to go, and a long mix can play for hours. A leaked link plays
that one track for at most a day.

The reverse proxy only needs to forward two paths to the skill (port 5000 in the Docker image):

- `/`, the skill endpoint (Alexa sends `POST` requests).
- `/stream/`, the audio (`GET` and `HEAD`, with the `Range` header).

Everything else can return 404. If `NAVI_PUBLIC_URL` has a path, such as `https://example.test/alexa`, forward
`/alexa` and `/alexa/stream/` and strip the `/alexa` prefix. A minimal nginx example:

```nginx
location = / { proxy_pass http://asknavidrome:5000; }
location /stream/ { proxy_pass http://asknavidrome:5000; proxy_buffering off; }
location / { return 404; }
```

Notes:

- Stream links accept track IDs made of letters, digits, `-` and `_`, which covers Navidrome's IDs. A track with any
  other character in its ID is refused rather than streamed.
- Use the same base URL as the HTTPS endpoint of the skill in the Alexa developer console.
- The skill always checks the signature and timestamp of Alexa requests and refuses requests made for a skill ID other
  than `NAVI_SKILL_ID`.
- The skill hides link signatures and Navidrome tokens in its own logs. Reverse proxy access logs record full URLs
  too: leave the query string out of them, or keep those logs private.
- The built-in web server answers each request in its own thread, so a long track never delays the replies to Alexa.
  At most 8 streams play at the same time; further stream requests get status 503 until one ends. A connection that
  sends or reads nothing for 2 minutes is closed.
- Set HSTS on the reverse proxy; the skill does not send it.

### A separate Navidrome user for the skill

Give the skill its own Navidrome user without admin rights, and use it for `NAVI_USER` and `NAVI_PASS`. The password
is stored in the skill's environment; with a normal user, anyone who reads it can play and star music but cannot
change users, libraries or server settings. Navidrome playlists belong to the user who made them, so make the
playlists you want to ask for public, or create them with that user. Plays and stars from Alexa are recorded for that
user too.

## Checks

`scripts/check.sh` byte-compiles the skill, validates the interaction models and runs the unit tests in `tests/`
against a fake Subsonic server. It never contacts a media server or Amazon. The first run creates a virtual environment
in `~/.cache/asknavidrome-venv` and installs `skill/requirements-docker.txt`.

```bash
scripts/check.sh
git config core.hooksPath .githooks   # optional: run the checks before every push
```
