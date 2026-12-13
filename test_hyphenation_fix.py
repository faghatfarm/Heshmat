import re
import unittest

# Mirrors the repair cases installed by apply_hyphenation_fix.py.
HYPHENS = r"[-\u00ad\u2010-\u2014\u2212]"
PATTERN = re.compile(
    rf"(?P<left>[^\W\d_]{{2,}})(?P<hyphen>{HYPHENS})"
    r"(?P<gap>[ \t]*(?:\n[ \t]*|[ \t]+))(?P<right>[^\W\d_]+)",
    re.UNICODE,
)
KEEP = {"well-known", "long-term", "short-term", "high-quality", "low-cost",
        "part-time", "full-time", "self-esteem", "first-class", "second-hand",
        "third-party", "up-to-date", "non-fiction", "anti-inflammatory",
        "co-worker", "pre-existing", "post-war", "multi-purpose", "cross-platform",
        "over-the-counter", "in-law", "one-way"}

def repair(text):
    value = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    def sub(m):
        left, hyphen, gap, right = (m.group(k) for k in ("left", "hyphen", "gap", "right"))
        if hyphen != "\u00ad" and f"{left}-{right}".casefold() in KEEP:
            return f"{left}-{right}"
        lower = right[0].islower() or not right[0].isupper()
        if hyphen == "\u00ad" or ("\n" in gap and lower) or (gap and "\n" not in gap and left.isupper() and right[0].islower()):
            return left + right
        return f"{left}{hyphen} {right}"
    old = None
    while old != value:
        old, value = value, PATTERN.sub(sub, value)
    return value

class HyphenationTests(unittest.TestCase):
    def test_line_end_word(self):
        self.assertEqual(repair("EMO-\ntional"), "EMOtional")
    def test_optional_spaces_and_crlf(self):
        self.assertEqual(repair("inter- \r\n national"), "international")
    def test_ocr_flattened_caps_break(self):
        self.assertEqual(repair("EMO- tional"), "EMOtional")
    def test_soft_hyphen(self):
        self.assertEqual(repair("inter\u00ad\nnational"), "international")
    def test_unicode_hyphen(self):
        self.assertEqual(repair("inter\u2011\nnational"), "international")
    def test_real_compound_is_preserved(self):
        self.assertEqual(repair("well-\nknown"), "well-known")
    def test_capitalized_next_word_is_not_joined(self):
        self.assertEqual(repair("end-\nAnother"), "end- Another")
    def test_unrelated_words_untouched(self):
        self.assertEqual(repair("The emotional response was strong."), "The emotional response was strong.")

if __name__ == "__main__":
    unittest.main(verbosity=2)
