"""Timing repairs must only add corroborated words, preserving the original cues."""
import unittest
from types import SimpleNamespace
from kokoro_timing import boundaries
from narrator import word_marks


class LinkedSpeechTests(unittest.TestCase):
    def align(self, text, phones, refs, lang="en-us"):
        timings, end = [], 0.
        for i, phone in enumerate(phones):
            begin, end = end, end + .02 + (i % 5) * .007
            timings.append(SimpleNamespace(phoneme=phone, start=begin, end=end))
        tok = SimpleNamespace(phonemize=lambda *_: refs)
        return boundaries(text, timings, end, tok, lang), timings

    def test_tap_and_schwa_have_distinct_encoder_intervals(self):
        text = "I knew not a damn thing"
        phones = "aɪ nˈuː nˌɑːɾə dˈæm θˈɪŋ"
        refs = "ˈaɪ; nˈuː; nˈɑːt; ˈeɪ; dˈæm; θˈɪŋ"
        words, t = self.align(text, phones, refs)
        self.assertEqual([w[2] for w in words], text.split())
        tap = phones.index("ɾ")
        self.assertEqual(words[2][0], t[phones.index("nˌ")].start)
        self.assertAlmostEqual(sum(words[2][:2]), t[tap].end)
        self.assertEqual(words[3][0], t[tap+1].start)
        self.assertAlmostEqual(sum(words[3][:2]), t[tap+1].end)
        marks = word_marks(text, words, 0, 0, 240000)
        self.assertEqual([text[a:b] for _, _, a, b in marks], text.split())
        self.assertTrue(all(x[1] <= y[0] for x, y in zip(marks, marks[1:])))
        # The unchanged dialect path gives the original partial timing records.
        old, _ = self.align(text, phones, refs, "en-gb")
        self.assertEqual(old, words[:2] + words[4:])

    def test_repeated_pairs_preserve_offsets(self):
        text = "Not a lot and not a little"
        words, _ = self.align(text, "nɑɾə lɑt ænd nɑɾə lɪɾəl", "nɑt;eɪ;lɑt;ænd;nɑt;eɪ;lɪɾəl")
        self.assertEqual([w[3] for w in words], [0, 4, 6, 10, 14, 18, 20])

    def test_applies_to_other_words_ending_in_t(self):
        words, _ = self.align("at a table", "æɾə teɪbəl", "æt;eɪ;teɪbəl")
        self.assertEqual([w[2] for w in words], ["at", "a", "table"])

    def test_missing_extra_or_unrelated_sounds_are_not_assigned(self):
        for run in ("nɑɾ", "nɑɾəp", "nɑpə", "bɑɾə", "nɑɾəɾə"):
            with self.subTest(run=run):
                words, _ = self.align("knew not a thing", "nu " + run + " θɪŋ", "nu;nɑt;eɪ;θɪŋ")
                self.assertEqual([w[2] for w in words], ["knew", "thing"])

    def test_no_repair_across_punctuation(self):
        words, _ = self.align("knew not. A thing", "nu nɑɾə θɪŋ", "nu;nɑt;eɪ;θɪŋ")
        self.assertEqual([w[2] for w in words], ["knew", "thing"])
