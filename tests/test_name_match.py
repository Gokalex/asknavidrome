import time
import unittest
from unittest import mock

from tests import support  # noqa: F401
from asknavidrome import name_match
from asknavidrome.name_match import match_name, normalise, rank

PLAYLISTS = [
    {'id': '1', 'name': 'Musica per Lavorare'},
    {'id': '2', 'name': 'Rock anni 80'},
    {'id': '3', 'name': 'Canzoni di Natale'},
    {'id': '4', 'name': 'Chill Out'},
    {'id': '5', 'name': "L'estate più calda"},
    {'id': '6', 'name': 'Top 20'},
    {'id': '7', 'name': 'Road Trip'},
    {'id': '8', 'name': 'Rock Classics'},
    {'id': '9', 'name': 'Party Mix 1'},
    {'id': '10', 'name': 'Party Mix 2'},
    {'id': '11', 'name': 'Café del Mar'},
]


def find(spoken, playlists=PLAYLISTS):
    result = match_name(spoken, playlists, lambda item: item.get('name'))
    return [item['id'] for item in result.matches], [item['id'] for item in result.suggestions]


class NormaliseTest(unittest.TestCase):

    def test_case_accents_and_punctuation(self):
        self.assertEqual(normalise('Città  Più-BELLA!'), ('citta', 'piu', 'bella'))
        self.assertEqual(normalise('AC/DC'), ('ac', 'dc'))
        self.assertEqual(normalise('Straße'), ('strasse',))

    def test_articles_and_filler_words(self):
        self.assertEqual(normalise('la playlist estate'), ('estate',))
        self.assertEqual(normalise('la mia playlist rock e pop'), ('rock', 'pop'))
        self.assertEqual(normalise("l'estate"), ('estate',))
        self.assertEqual(normalise('the playlist rock and roll'), ('rock', 'roll'))
        self.assertEqual(normalise('my road trip playlist'), ('road', 'trip'))

    def test_a_name_made_only_of_filler_words_is_kept(self):
        self.assertEqual(normalise('The The'), ('the', 'the'))

    def test_number_words_become_digits(self):
        for text, expected in (('top ten', ('top', '10')), ('top dieci', ('top', '10')), ('zero', ('0',)),
                               ('twenty', ('20',)), ('venti', ('20',)), ('diciannove', ('19',)),
                               ('nineteen', ('19',)), ('anni ottanta', ('anni', '80')), ('ventuno', ('21',)),
                               ('ventitré', ('23',)), ('trentotto', ('38',)), ('twenty one', ('21',)),
                               ('twenty-one', ('21',)), ('007', ('7',)), ('Top 010', ('top', '10'))):
            with self.subTest(text=text):
                self.assertEqual(normalise(text), expected)

    def test_hostile_input(self):
        self.assertEqual(normalise('rock\x00\x1b[31m‮songs\n'), ('rock', '31m', 'songs'))
        self.assertEqual(normalise(None), ())
        self.assertEqual(normalise(42), ())
        self.assertEqual(normalise('!!! ... ???'), ())
        self.assertLessEqual(len(''.join(normalise('a' * 100_000))), name_match.MAX_LENGTH)
        self.assertLessEqual(len(' '.join(normalise('ﷺ' * 10_000))), name_match.MAX_LENGTH)


class MatchNameTest(unittest.TestCase):

    def test_spoken_names_match_in_italian(self):
        cases = {
            'la playlist musica per lavorare': '1',
            'rock anni ottanta': '2',
            'canzoni di natalle': '3',
            "l'estate piu calda": '5',
            'la mia playlist top venti': '6',
            'cafe del mar': '11',
        }
        for spoken, playlist_id in cases.items():
            with self.subTest(spoken=spoken):
                self.assertEqual(find(spoken), ([playlist_id], []))

    def test_spoken_names_match_in_english(self):
        cases = {
            'the road trip playlist': '7',
            'my road trip': '7',
            'chillout': '4',
            'chill out': '4',
            'top twenty': '6',
            'rock classic': '8',
            'trip road': '7',
        }
        for spoken, playlist_id in cases.items():
            with self.subTest(spoken=spoken):
                self.assertEqual(find(spoken), ([playlist_id], []))

    def test_near_miss_gives_suggestions(self):
        matches, suggestions = find('rock')

        self.assertEqual(matches, [])
        self.assertEqual(set(suggestions), {'2', '8'})

    def test_nothing_close(self):
        self.assertEqual(find('jazz notturno'), ([], []))
        self.assertEqual(find(''), ([], []))
        self.assertEqual(find('the'), ([], []))

    def test_ties_return_every_tied_name(self):
        playlists = [{'id': 'a', 'name': 'Rock Italiano'}, {'id': 'b', 'name': 'Italiano Rock'}]

        self.assertEqual(find('rock italiana', playlists), (['a', 'b'], []))

    def test_different_numbers_are_only_suggested(self):
        playlists = [{'id': 'a', 'name': 'Anni 80'}, {'id': 'b', 'name': 'Volume 2'}, {'id': 'c', 'name': 'Volume 3'}]

        self.assertEqual(find('anni novanta', playlists), ([], ['a']))
        self.assertEqual(find('volume 4', playlists), ([], ['b', 'c']))
        self.assertEqual(find('party mix'), ([], ['9', '10']))
        self.assertEqual(find('volume due', playlists), (['b'], []))

    def test_an_exact_name_beats_close_ones(self):
        playlists = [{'id': 'a', 'name': 'Chillout'}, {'id': 'b', 'name': 'Chill Out'}, {'id': 'c', 'name': 'Chill'}]

        self.assertEqual(find('chill out', playlists), (['b'], []))
        self.assertEqual(find('chill', playlists), (['c'], []))

    def test_filler_words_break_ties_between_exact_names(self):
        playlists = [{'id': 'a', 'name': 'Estate'}, {'id': 'b', 'name': "L'estate"}, {'id': 'c', 'name': 'La mia estate'}]

        self.assertEqual(find('estate', playlists), (['a'], []))
        self.assertEqual(find("l'estate", playlists), (['b'], []))
        self.assertEqual(find('la mia estate', playlists), (['c'], []))
        self.assertEqual(find('la playlist estate', playlists), (['a', 'b', 'c'], []))

    def test_short_names_need_the_same_words(self):
        playlists = [{'id': 'a', 'name': 'Rocky'}, {'id': 'b', 'name': 'Alive'}, {'id': 'c', 'name': 'Jazz'}]

        self.assertEqual(find('rock', playlists), ([], ['a']))
        self.assertEqual(find('live', playlists), ([], ['b']))
        self.assertEqual(find('jaz', playlists), ([], ['c']))
        self.assertEqual(find('the jazz', playlists), (['c'], []))

    def test_names_with_extra_words_are_only_suggested(self):
        albums = [{'id': 'a', 'name': 'Greatest Hits II'}, {'id': 'b', 'name': 'Greatest Hits III'},
                  {'id': 'c', 'name': 'Anni 90'}, {'id': 'd', 'name': 'Anni 80 hits'}]

        self.assertEqual(find('greatest hits', albums), ([], ['a', 'b']))
        self.assertEqual(find('anni 80', albums), ([], ['d', 'c']))

    def test_names_that_sound_the_same_are_suggested_once(self):
        playlists = [{'id': 'a', 'name': 'Rock Hits'}, {'id': 'b', 'name': 'rock hits!'},
                     {'id': 'c', 'name': 'Rock Classics'}]

        self.assertEqual(find('rock', playlists), ([], ['a', 'c']))

    def test_ties_stay_above_the_threshold(self):
        playlists = [{'id': 'a', 'name': 'A'}, {'id': 'b', 'name': 'B'}, {'id': 'c', 'name': 'C'}]
        scores = {('a',): 0.86, ('b',): 0.85, ('c',): 0.845}

        with mock.patch.object(name_match, 'score', side_effect=lambda spoken, name: (False, scores[name])):
            self.assertEqual(find('x', playlists), (['a', 'b'], []))

    def test_same_name_twice_matches_both(self):
        playlists = [{'id': 'a', 'name': 'Rock'}, {'id': 'b', 'name': 'rock!'}]

        self.assertEqual(find('rock', playlists), (['a', 'b'], []))

    def test_at_most_three_suggestions(self):
        playlists = [{'id': str(number), 'name': f'Summer {word}'}
                     for number, word in enumerate(['hits', 'mix', 'party', 'beach', 'road'])]

        matches, suggestions = find('summer', playlists)

        self.assertEqual(matches, [])
        self.assertEqual(len(suggestions), name_match.MAX_SUGGESTIONS)

    def test_empty_playlist_list(self):
        self.assertEqual(find('rock', []), ([], []))

    def test_unusable_names_are_ignored(self):
        playlists = [{'id': 'a'}, {'id': 'b', 'name': None}, {'id': 'c', 'name': 7}, {'id': 'd', 'name': 'Rock'}]

        self.assertEqual(find('rock', playlists), (['d'], []))

    def test_long_hostile_text_is_quick(self):
        playlists = [{'id': str(number), 'name': f'Playlist {number} ' + 'x' * 500} for number in range(500)]
        spoken = 'ab\x00' * 50_000

        started = time.monotonic()
        result = find(spoken, playlists)

        self.assertEqual(result, ([], []))
        self.assertLess(time.monotonic() - started, 5)


class RankTest(unittest.TestCase):

    def test_closest_name_first(self):
        artists = [{'name': 'Queens of the Stone Age'}, {'name': 'Queen'}, {'name': 'Queen Latifah'}]

        self.assertEqual([item['name'] for item in rank('queen', artists, lambda item: item['name'])],
                         ['Queen', 'Queen Latifah', 'Queens of the Stone Age'])

    def test_equal_scores_keep_their_order(self):
        items = [{'name': 'x one'}, {'name': 'x two'}, {'name': None}]

        self.assertEqual(rank('nothing alike', items, lambda item: item['name']), items)


if __name__ == '__main__':
    unittest.main()
