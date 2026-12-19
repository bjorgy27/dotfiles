"""Tests for q_speech.py (the panel's numerals-to-speech normaliser). Run: python3 -m pytest -q test_q_speech.py
or python3 test_q_speech.py."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from q_speech import int_words, number_words, speech_text  # noqa: E402


class Numbers(unittest.TestCase):
    def test_int_words(self):
        for n, want in ((0, "zero"), (6, "six"), (13, "thirteen"), (20, "twenty"), (26, "twenty six"),
                        (100, "one hundred"), (250, "two hundred fifty"), (1000, "one thousand"),
                        (12800, "twelve thousand eight hundred"), (1000001, "one million one"),
                        (2026, "two thousand twenty six")):
            self.assertEqual(int_words(n), want)

    def test_number_words(self):
        for tok, want in (("0.3", "zero point three"), ("1.8", "one point eight"), ("4.8", "four point eight"),
                          ("26.85", "twenty six point eight five"), ("2.15", "two point one five"),
                          ("12,800", "twelve thousand eight hundred"), ("−0.3", "minus zero point three"),
                          ("-5", "minus five"), ("+5", "plus five"), ("007", "zero zero seven")):
            self.assertEqual(number_words(tok), want)


class Speech(unittest.TestCase):
    def check(self, text, want):
        self.assertEqual(speech_text(text), want)

    # Beck's examples
    def test_degrees(self):
        self.check("0.3°", "zero point three degrees")
        self.check("It moves 1° per step.", "It moves one degree per step.")
        self.check("1.8° / 6 = 0.3°", "one point eight degrees divided by six equals zero point three degrees")
        self.check("1.8°/6 = 0.3°", "one point eight degrees divided by six equals zero point three degrees")
        self.check("It's 20 °C and 68°F.", "It's twenty degrees Celsius and sixty eight degrees Fahrenheit.")
        self.check("Max 90°/s.", "Max ninety degrees per second.")
        self.check("1.8°/step", "one point eight degrees per step")

    def test_ratio(self):
        self.check("a 26.85:1 gearbox", "a twenty six point eight five to one gearbox")
        self.check("16:9 screen, 1:100 scale", "sixteen to nine screen, one to one hundred scale")

    def test_plain_numbers_untouched(self):
        for s in ("The ratio is 4.8, so 3 agents are running.", "RTX 4070 SUPER", "Python 3.12 on OpenClaw 2026.11.3",
                  "It's due 2026-12-09 at 12:30 pm.", "B650-A board", "24/7 and 12/09 and 3/4", "and/or",
                  "about 5m ago in the 1990s and your 30s", "Plan B.", "[chuckles] fair enough...", "v2.3 build",
                  "$12,800 total", "1st and 2nd", "Q3 report", ""):
            self.check(s, s)

    def test_counts_with_groups(self):
        self.check("12,800 steps", "twelve thousand eight hundred steps")
        self.check("12,800 steps/rev", "twelve thousand eight hundred steps per rev")

    def test_units(self):
        self.check("2.15 km", "two point one five kilometers")
        self.check("1 km", "one kilometer")
        self.check("30 %", "thirty percent")
        self.check("a 50% chance", "a fifty percent chance")
        self.check("5 m away, 2 s later", "five meters away, two seconds later")
        self.check("12V and 3.3 V", "twelve volts and three point three volts")
        self.check("0.4 N·m holding torque", "zero point four newton meters holding torque")
        self.check("1 N·m", "one newton meter")
        self.check("Runs at 3,000 rpm.", "Runs at three thousand RPM.")
        self.check("1.2 A per phase", "one point two amps per phase")
        self.check("100 Hz, 16 MHz", "one hundred hertz, sixteen megahertz")
        self.check("200 deg/s", "two hundred degrees per second")
        self.check("9.81 m/s²", "nine point eight one meters per second squared")
        self.check("9.81 m/s^2", "nine point eight one meters per second squared")
        self.check("10 ms", "ten milliseconds")
        self.check("16 GB", "sixteen gigabytes")
        self.check("5 mm/rev", "five millimeters per rev")
        self.check("60 frames/s", "60 frames per second")

    def test_ranges(self):
        self.check("3-4 mm", "three to four millimeters")
        self.check("20–30 %", "twenty to thirty percent")
        self.check("pages 3-4", "pages 3-4")

    def test_operators(self):
        self.check("3 × 4 = 12", "three times four equals twelve")
        self.check("5 - 3 = 2", "five minus three equals two")
        self.check("x = 3", "x equals three")
        self.check("±0.1 mm", "plus or minus zero point one millimeters")
        self.check("5 ± 0.1", "five plus or minus zero point one")
        self.check("−0.3° offset", "minus zero point three degrees offset")
        self.check("x ≈ 3", "x is about three")
        self.check("takes ≈ 5 ms", "takes about five milliseconds")
        self.check("~5 ms", "about five milliseconds")
        self.check("under < 5 ms", "under less than five milliseconds")
        self.check("2^10", "two to the power of ten")
        self.check("x^2 + 1", "x squared plus one")
        self.check("x²", "x squared")
        self.check("2π", "2 pi")
        self.check("θ = 30°", "theta equals thirty degrees")
        self.check("√2", "square root of 2")
        self.check("3+4", "three plus four")
        self.check("10 ÷ 2", "ten divided by two")

    def test_whitespace_kept(self):
        self.assertEqual(speech_text("  0.3° "), "  zero point three degrees ")

    def test_idempotent_on_words(self):
        once = speech_text("1.8° / 6 = 0.3°, 26.85:1, 2.15 km, 30 %")
        self.assertEqual(speech_text(once), once)


if __name__ == "__main__":
    unittest.main()
