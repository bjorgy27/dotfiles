"""Numbers and symbols to spoken words for the Q panel's TTS (Beck, 2026-12-09: "physical numbers in math or
counting need to be arabic numerals and math symbols").

The panel shows what Q wrote (0.3°, 1.8° / 6 = 0.3°, 26.85:1, 2.15 km, 30 %); speech_text() rewrites only the
text sent to a TTS backend, so the voice says "zero point three degrees" while the screen keeps the numerals.

Scope on purpose: a number becomes words only where it carries a unit or symbol, sits in a ratio or a range with a
unit, or is an operand of a math operator; plain numbers elsewhere (years, model numbers, versions, prices, counts)
go to the TTS engine as before. Times (12:30), ISO dates (2026-12-09) and dotted versions or addresses (2026.11.3)
never change. Audio tags ([chuckles]) and the ... hesitation pass through. Pure function, only `re`: tested by
test_q_speech.py.
"""
import re

# ---------------------------------------------------------------- numbers to words
_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_SCALES = ((10 ** 12, "trillion"), (10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand"))
_DIGIT = {str(i): w for i, w in enumerate(_ONES[:10])}


def _under_1000(n):
    out = []
    if n >= 100:
        out += [_ONES[n // 100], "hundred"]
        n %= 100
    if n >= 20:
        out.append(_TENS[n // 10])
        if n % 10:
            out.append(_ONES[n % 10])
    elif n:
        out.append(_ONES[n])
    return out


def int_words(n):
    """Cardinal in words, American style (no "and"): 12800 -> twelve thousand eight hundred."""
    if n == 0:
        return "zero"
    if n >= 10 ** 15:
        return " ".join(_DIGIT[d] for d in str(n))
    out = []
    for size, name in _SCALES:
        if n >= size:
            out += _under_1000(n // size) + [name]
            n %= size
    return " ".join(out + _under_1000(n))


def number_words(tok):
    """A written number to words: '12,800' -> twelve thousand eight hundred, '26.85' -> twenty six point eight five,
    '−0.3' -> minus zero point three, '+5' -> plus five. Digits after the point are read one by one."""
    t = tok.strip()
    sign = ""
    if t[:1] in "-−":
        sign, t = "minus ", t[1:]
    elif t[:1] == "+":
        sign, t = "plus ", t[1:]
    whole, _, frac = t.replace(",", "").partition(".")
    if len(whole) > 1 and whole.startswith("0"):
        words = " ".join(_DIGIT[d] for d in whole)          # 007: read as digits
    else:
        words = int_words(int(whole or "0"))
    if frac:
        words += " point " + " ".join(_DIGIT[d] for d in frac)
    return sign + words


def _is_one(tok):
    return tok.strip().lstrip("+-−") == "1"


# ---------------------------------------------------------------- units
# symbol -> (singular, plural); the longest symbol wins. _SPACED units count only with a space after the number
# ("5 m", "2 s"): glued to a number they are too often something else ("5m" minutes, "30s" a decade).
_U = {
    # length, area, volume
    "nm": ("nanometer", "nanometers"), "µm": ("micrometer", "micrometers"), "μm": ("micrometer", "micrometers"),
    "mm": ("millimeter", "millimeters"), "cm": ("centimeter", "centimeters"), "m": ("meter", "meters"),
    "km": ("kilometer", "kilometers"), "ft": ("foot", "feet"),
    "mm²": ("square millimeter", "square millimeters"), "cm²": ("square centimeter", "square centimeters"),
    "m²": ("square meter", "square meters"), "km²": ("square kilometer", "square kilometers"),
    "mm³": ("cubic millimeter", "cubic millimeters"), "cm³": ("cubic centimeter", "cubic centimeters"),
    "m³": ("cubic meter", "cubic meters"), "mL": ("milliliter", "milliliters"), "ml": ("milliliter", "milliliters"),
    "L": ("liter", "liters"),
    # mass, force, torque, pressure, energy
    "mg": ("milligram", "milligrams"), "g": ("gram", "grams"), "kg": ("kilogram", "kilograms"),
    "lb": ("pound", "pounds"), "lbs": ("pounds", "pounds"), "oz": ("ounce", "ounces"),
    "N": ("newton", "newtons"), "mN": ("millinewton", "millinewtons"), "kN": ("kilonewton", "kilonewtons"),
    "N·m": ("newton meter", "newton meters"), "N⋅m": ("newton meter", "newton meters"),
    "Nm": ("newton meter", "newton meters"), "mN·m": ("millinewton meter", "millinewton meters"),
    "mNm": ("millinewton meter", "millinewton meters"), "kN·m": ("kilonewton meter", "kilonewton meters"),
    "N·cm": ("newton centimeter", "newton centimeters"), "Ncm": ("newton centimeter", "newton centimeters"),
    "Pa": ("pascal", "pascals"), "kPa": ("kilopascal", "kilopascals"), "MPa": ("megapascal", "megapascals"),
    "GPa": ("gigapascal", "gigapascals"), "psi": ("P S I", "P S I"),
    "J": ("joule", "joules"), "kJ": ("kilojoule", "kilojoules"), "MJ": ("megajoule", "megajoules"),
    "kcal": ("kilocalorie", "kilocalories"),
    # time, frequency, rates
    "ns": ("nanosecond", "nanoseconds"), "µs": ("microsecond", "microseconds"), "μs": ("microsecond", "microseconds"),
    "ms": ("millisecond", "milliseconds"), "s": ("second", "seconds"), "sec": ("second", "seconds"),
    "secs": ("seconds", "seconds"), "min": ("minute", "minutes"), "mins": ("minutes", "minutes"),
    "h": ("hour", "hours"), "hr": ("hour", "hours"), "hrs": ("hours", "hours"),
    "Hz": ("hertz", "hertz"), "kHz": ("kilohertz", "kilohertz"), "MHz": ("megahertz", "megahertz"),
    "GHz": ("gigahertz", "gigahertz"), "rpm": ("RPM", "RPM"), "fps": ("frame per second", "frames per second"),
    # electrical
    "mV": ("millivolt", "millivolts"), "V": ("volt", "volts"), "kV": ("kilovolt", "kilovolts"),
    "µA": ("microamp", "microamps"), "μA": ("microamp", "microamps"), "mA": ("milliamp", "milliamps"),
    "A": ("amp", "amps"), "mW": ("milliwatt", "milliwatts"), "W": ("watt", "watts"), "kW": ("kilowatt", "kilowatts"),
    "MW": ("megawatt", "megawatts"), "Wh": ("watt hour", "watt hours"), "kWh": ("kilowatt hour", "kilowatt hours"),
    "mAh": ("milliamp hour", "milliamp hours"), "Ah": ("amp hour", "amp hours"), "Ω": ("ohm", "ohms"),
    "mΩ": ("milliohm", "milliohms"), "kΩ": ("kilohm", "kilohms"), "MΩ": ("megohm", "megohms"),
    "µF": ("microfarad", "microfarads"), "μF": ("microfarad", "microfarads"), "nF": ("nanofarad", "nanofarads"),
    "pF": ("picofarad", "picofarads"), "mH": ("millihenry", "millihenries"), "µH": ("microhenry", "microhenries"),
    "μH": ("microhenry", "microhenries"), "dB": ("decibel", "decibels"),
    # angles, speed, acceleration
    "deg": ("degree", "degrees"), "rad": ("radian", "radians"), "mrad": ("milliradian", "milliradians"),
    "deg/s": ("degree per second", "degrees per second"), "rad/s": ("radian per second", "radians per second"),
    "deg/s²": ("degree per second squared", "degrees per second squared"),
    "rad/s²": ("radian per second squared", "radians per second squared"),
    "m/s": ("meter per second", "meters per second"), "mm/s": ("millimeter per second", "millimeters per second"),
    "cm/s": ("centimeter per second", "centimeters per second"), "km/h": ("kilometer per hour", "kilometers per hour"),
    "kph": ("kilometer per hour", "kilometers per hour"), "mph": ("mile per hour", "miles per hour"),
    "ft/s": ("foot per second", "feet per second"),
    "m/s²": ("meter per second squared", "meters per second squared"),
    "mm/s²": ("millimeter per second squared", "millimeters per second squared"),
    # data
    "kB": ("kilobyte", "kilobytes"), "KB": ("kilobyte", "kilobytes"), "MB": ("megabyte", "megabytes"),
    "GB": ("gigabyte", "gigabytes"), "TB": ("terabyte", "terabytes"), "KiB": ("kibibyte", "kibibytes"),
    "MiB": ("mebibyte", "mebibytes"), "GiB": ("gibibyte", "gibibytes"), "TiB": ("tebibyte", "tebibytes"),
    "kbps": ("kilobit per second", "kilobits per second"), "Mbps": ("megabit per second", "megabits per second"),
    "Gbps": ("gigabit per second", "gigabits per second"), "MB/s": ("megabyte per second", "megabytes per second"),
    "GB/s": ("gigabyte per second", "gigabytes per second"), "px": ("pixel", "pixels"), "dpi": ("D P I", "D P I"),
    "ppm": ("part per million", "parts per million"),
}
_SPACED = {"m", "g", "s", "h", "A", "N", "J", "L"}
_UNIT_ALT = "|".join(re.escape(u) for u in sorted(_U, key=len, reverse=True))

# a written number: optional sign, digits with optional 3-digit comma groups, optional decimals. Never glued on the
# left to a letter, a dot, a sign or another number (B650, v2.3, 3-4), never followed by a dot-digit or comma-digit.
_NUM = r"[-−+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_NL = r"(?<![\w.,:/^\-−+$€£¥])"
_NR = r"(?![,.]?\d)"
_UNIT_RX = re.compile(_NL + r"(" + _NUM + r")" + _NR + r"(\s?)(" + _UNIT_ALT + r")(?![\w/²³·⋅^°])")
_DEG_RX = re.compile(_NL + r"(" + _NUM + r")" + _NR + r"\s?°(?:\s?([CF])(?!\w)|(/s²|/s)(?![\w²]))?")
_PCT_RX = re.compile(_NL + r"(" + _NUM + r")" + _NR + r"\s?%")
_RATIO_RX = re.compile(_NL + r"(" + _NUM + r"):(" + _NUM + r")(?![\w:]|[,.]\d)")
_RANGE_RX = re.compile(_NL + r"(" + _NUM + r")[-–](?=" + r"\d[\d,.]*\s?(?:°|%|(?:" + _UNIT_ALT + r")(?![\w])))")
_PER_RX = re.compile(_NL + r"(" + _NUM + r")" + _NR + r"(\s?)([a-zA-Zµμ°]+)/([a-zA-Z]+)(?![\w/²^])")
_PER_STOP = {"and", "or", "nor", "but", "if", "then", "with", "without", "from", "to", "in", "on", "at", "by", "for",
             "of", "the", "a", "an", "he", "she", "they", "his", "her", "their", "yes", "no"}
_BARE_RX = re.compile(_NL + r"(" + _NUM + r")(?![,.]?\d|\w)")
_GROUPED_RX = re.compile(_NL + r"([-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?)(?![,.]?\d|\w)")
_PER_RIGHT = {"s": "second", "ms": "millisecond", "min": "minute", "h": "hour", "hr": "hour"}

# never changed: times (12:30, 9:05:10 pm), ISO dates, dotted versions or addresses
_PROTECT = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?(?!\d)(?:\s?[AaPp]\.?[Mm]\b\.?)?"
                      r"|\b\d{4}-\d{2}-\d{2}\b"
                      r"|\b\d+(?:\.\d+){2,}\b")

# operators become private-use marks first (so later passes see an operator, not a word), words at the very end
_WORDS = ("equals", "is about", "about", "is not equal to", "not equal to", "is less than or equal to", "at most",
          "is greater than or equal to", "at least", "is less than", "less than", "is greater than", "more than",
          "plus or minus", "times", "divided by", "plus", "minus", "to", "to the power of", "squared", "cubed")
_M = {w: chr(0xE000 + i) for i, w in enumerate(_WORDS)}
_WORD_OF = {c: w for w, c in _M.items()}
_MARKS = "".join(_M.values())
_VAR = "a-zA-Zθωαβγλσφτρ"
# the operand on an operator's left: a number (with its unit), a closing bracket or symbol, a lone letter (x = 3)
_LEFT = r"(\d(?:\s?(?:" + _UNIT_ALT + r"))?(?![\w])|[)°%²³]|(?<![\w.])[" + _VAR + r"](?!\w))"
_RIGHT = r"(?=[\d(√π]|[-−+]\d|[" + _VAR + r"](?!\w))"

_GREEK = {"α": "alpha", "β": "beta", "γ": "gamma", "Δ": "delta", "δ": "delta", "θ": "theta", "λ": "lambda",
          "μ": "mu", "π": "pi", "ρ": "rho", "σ": "sigma", "τ": "tau", "φ": "phi", "ω": "omega", "Ω": "omega"}
_FAST = re.compile(r"[\d°%±×÷=≈≠≤≥√π²³~<>^·⋅→−" + "".join(_GREEK) + "]")


def _mk(word):
    return f" {_M[word]} "


def _num_unit(m):
    num, unit = m.group(1), m.group(3)
    if unit in _SPACED and not m.group(2):
        return m.group(0)                                   # "5m", "30s": not read as a unit
    sing, plur = _U[unit]
    return f"{number_words(num)} {sing if _is_one(num) else plur}"


def _deg(m):
    num = m.group(1)
    tail = {"C": " Celsius", "F": " Fahrenheit", "/s": " per second", "/s²": " per second squared"}
    return f"{number_words(num)} {'degree' if _is_one(num) else 'degrees'}" + tail.get(m.group(2) or m.group(3), "")


def _ratio(m):
    a, b = m.group(1), m.group(2)
    if re.fullmatch(r"\d{1,2}", a) and re.fullmatch(r"\d{2}", b):
        return m.group(0)                                   # 12:30 is a time
    return f"{number_words(a)} to {number_words(b)}"


def _per(m):
    unit, right = m.group(3), m.group(4)
    if (f"{unit}/{right}" in _U or (unit, right) == ("°", "s") or unit.lower() in _PER_STOP
            or right.lower() in _PER_STOP):
        return m.group(0)                                   # m/s, km/h, °/s: the unit passes read those; and/or stays
    return f"{m.group(1)}{m.group(2)}{unit} per {_PER_RIGHT.get(right, right)}"


def _mark_ops(s):
    """The math signs everywhere; ASCII operators only between operands, so a hyphen, the slash in and/or, a date
    (12/09) or a quote mark stays as it is."""
    for op, with_is, bare in (("≈", "is about", "about"), ("≠", "is not equal to", "not equal to"),
                              ("≤", "is less than or equal to", "at most"),
                              ("≥", "is greater than or equal to", "at least")):
        s = re.sub(_LEFT + r"\s*" + op + r"\s*", lambda m, w=with_is: m.group(1) + _mk(w), s)
        s = re.sub(r"\s*" + op + r"\s*", _mk(bare), s)
    for op, word in (("=", "equals"), ("±", "plus or minus"), ("×", "times"), ("÷", "divided by"), ("→", "to")):
        s = re.sub(r"\s*" + op + r"\s*", _mk(word), s)
    # spaced between operands: 5 - 3, 1.8° / 6, 2 * 3, x + 1, 3 < 5, and U+2212 minus spaced or glued
    for op, word in (("-", "minus"), ("/", "divided by"), ("*", "times"), ("+", "plus"), ("<", "is less than"),
                     (">", "is greater than"), ("~", "is about"), ("·", "times"), ("⋅", "times")):
        s = re.sub(_LEFT + r"\s+" + re.escape(op) + r"\s+" + _RIGHT, lambda m, w=word: m.group(1) + _mk(w), s)
    s = re.sub(_LEFT + r"\s*−\s*" + _RIGHT, lambda m: m.group(1) + _mk("minus"), s)
    # glued between numbers: 3+4, 2*3, 2·3; a glued slash only next to a decimal or a symbol (1.8°/6, 4.8/2), so
    # 12/09, 3/4 and 24/7 stay as written
    s = re.sub(r"(?<=[\d)])([+*·⋅])(?=[\d(])", lambda m: _mk({"+": "plus"}.get(m.group(1), "times")), s)
    s = re.sub(r"(?<=[°%²³)])/(?=[\d(])", _mk("divided by"), s)
    s = re.sub(r"(\d\.\d+)/(?=\d)", lambda m: m.group(1) + _mk("divided by"), s)
    s = re.sub(r"(?<=\d)/(\d+\.\d)", lambda m: _mk("divided by") + m.group(1), s)
    # a leading comparison before a number: ~5 ms, <5 ms, > 1200 characters
    for op, word in (("~", "about"), ("<", "less than"), (">", "more than")):
        s = re.sub(r"(?:^|(?<=[\s(]))" + re.escape(op) + r"\s?(?=[\d.−-])", _mk(word).lstrip(), s)
    # powers: x^2 squared, ^3 cubed, 2^10 to the power of ten
    s = re.sub(r"(?<=[\w)])\^\s?2(?![\d.])", _mk("squared"), s)
    s = re.sub(r"(?<=[\w)])\^\s?3(?![\d.])", _mk("cubed"), s)
    s = re.sub(r"(?<=[\w)])\^\s?(?=[\d(a-z])", _mk("to the power of"), s)
    return s


def _operand_numbers(s):
    """A bare number next to an operator (the 6 in '... / 6 = ...') is read as words too."""
    def one(m):
        left, right = s[:m.start()].rstrip(), s[m.end():].lstrip()
        near = (left[-1:] and left[-1] in _MARKS) or (right[:1] and right[0] in _MARKS)
        return number_words(m.group(1)) if near else m.group(0)
    return _BARE_RX.sub(one, s)


def speech_text(s):
    """Text for a TTS backend: numerals with units, symbols and operators in words; everything else unchanged."""
    if not s or not _FAST.search(s):
        return s
    lead, body, trail = re.match(r"(\s*)(.*?)(\s*)$", s, re.S).groups()
    kept = []

    def keep(m):
        kept.append(m.group(0))
        return "" + chr(0xE200 + len(kept) - 1)
    t = _PROTECT.sub(keep, body)
    t = _RATIO_RX.sub(_ratio, t)
    t = _RANGE_RX.sub(lambda m: f"{number_words(m.group(1))} to ", t)
    t = _PER_RX.sub(_per, t)
    t = _mark_ops(t)
    t = _DEG_RX.sub(_deg, t)
    t = _PCT_RX.sub(lambda m: f"{number_words(m.group(1))} percent", t)
    t = _UNIT_RX.sub(_num_unit, t)
    t = _operand_numbers(t)
    t = _GROUPED_RX.sub(lambda m: number_words(m.group(1)), t)     # 12,800 is always a quantity
    t = re.sub(r"(?<=[\w)])\s?²", " squared", t)
    t = re.sub(r"(?<=[\w)])\s?³", " cubed", t)
    t = t.replace("√", " square root of ").replace("°", " degrees ").replace("%", " percent ")
    t = t.replace("²", " squared ").replace("³", " cubed ")
    t = re.sub("[" + "".join(_GREEK) + "]", lambda m: f" {_GREEK[m.group(0)]} ", t)
    t = re.sub(f"[{_MARKS}]", lambda m: f" {_WORD_OF[m.group(0)]} ", t)
    t = re.sub("([-])", lambda m: kept[ord(m.group(1)) - 0xE200], t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"(?<=\S) +([,.;:!?)])", r"\1", t)
    t = re.sub(r"\( +", "(", t)
    return lead + t.strip(" \t") + trail
