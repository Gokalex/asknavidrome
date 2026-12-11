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
4. Add your playlist names to the `playlist_names` slot type, then save and build the model.

Every locale shares the same endpoint, so one web service serves all your devices. The spoken replies are in
`skill/asknavidrome/strings.py`.

## Checks

`scripts/check.sh` byte-compiles the skill, validates the interaction models and runs the unit tests in `tests/`
against a fake Subsonic server. It never contacts a media server or Amazon. The first run creates a virtual environment
in `~/.cache/asknavidrome-venv` and installs `skill/requirements-docker.txt`.

```bash
scripts/check.sh
git config core.hooksPath .githooks   # optional: run the checks before every push
```
