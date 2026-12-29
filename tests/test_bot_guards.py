import re
import unittest


def _has_direction_contradiction(position, reasoning):
    pos = (position or "").strip().lower()
    if pos not in ("long", "short"):
        return None
    text = (reasoning or "").strip()
    if not text:
        return None
    first_clause = text.split("|", 1)[0].strip().lower()
    if re.search(r"\b(exit|close|cover|flat|invalidat)\b", first_clause):
        return None
    if pos == "long" and re.match(r"^(?:bearish\b|short\b(?![\s-]*(?:squeeze|covering|term|dte)))", first_clause):
        return f"position='long' contradicts thesis prefix '{first_clause[:50]}'"
    if pos == "short" and re.match(r"^(?:bullish\b|long\b(?![\s-]*(?:term|dated)))", first_clause):
        return f"position='short' contradicts thesis prefix '{first_clause[:50]}'"
    return None


class TestDirectionContradictionGuard(unittest.TestCase):
    def test_catches_sndk_sign_flip(self):
        res = _has_direction_contradiction("long", "Bearish SNDK | ASK_SWEEP W=8.1 PUT $85")
        self.assertIsNotNone(res)

    def test_catches_bullish_short_flip(self):
        res = _has_direction_contradiction("short", "Bullish NVDA | ASK_SWEEP CALL $140")
        self.assertIsNotNone(res)

    def test_allows_aligned_and_special_phrases(self):
        self.assertIsNone(_has_direction_contradiction("long", "Short squeeze setup | high short vol"))
        self.assertIsNone(_has_direction_contradiction("short", "Long-dated hedge reversal | bearish flow"))
        self.assertIsNone(_has_direction_contradiction("long", "Exit | Short thesis invalidated"))
        self.assertIsNone(_has_direction_contradiction("short", "Bearish tech swing | put sweep"))


if __name__ == "__main__":
    unittest.main()
