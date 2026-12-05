"""Music theory for analyze_pattern and check_bass: chord names from notes, segments that follow chord attacks, key
detection and Roman numerals. Pure functions over notes as (start, length, key) in ticks; no LYNX needed."""

from __future__ import annotations

from dataclasses import dataclass

SHARP = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLAT = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]

# chord qualities: suffix -> intervals above the root (pitch classes). Earlier entries win ties, so the plain
# triads and sevenths come first.
QUALITIES: list[tuple[str, tuple[int, ...]]] = [
    ("", (0, 4, 7)), ("m", (0, 3, 7)), ("7", (0, 4, 7, 10)), ("maj7", (0, 4, 7, 11)), ("m7", (0, 3, 7, 10)),
    ("dim", (0, 3, 6)), ("m7b5", (0, 3, 6, 10)), ("dim7", (0, 3, 6, 9)), ("aug", (0, 4, 8)),
    ("sus4", (0, 5, 7)), ("sus2", (0, 2, 7)), ("7sus4", (0, 5, 7, 10)), ("6", (0, 4, 7, 9)), ("m6", (0, 3, 7, 9)),
    ("add9", (0, 2, 4, 7)), ("madd9", (0, 2, 3, 7)), ("9", (0, 2, 4, 7, 10)), ("maj9", (0, 2, 4, 7, 11)),
    ("m9", (0, 2, 3, 7, 10)), ("mMaj7", (0, 3, 7, 11)), ("5", (0, 7)),
]

# Krumhansl-Kessler key profiles
MAJOR_PROFILE = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
MINOR_PROFILE = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]
MAJOR_SCALE = [0, 2, 4, 5, 7, 9, 11]
MINOR_SCALE = [0, 2, 3, 5, 7, 8, 10]
NUMERALS = ["I", "II", "III", "IV", "V", "VI", "VII"]
# keys spelled with flats (major tonic pitch classes); the rest use sharps
FLAT_MAJORS = {5, 10, 3, 8, 1, 6}  # F Bb Eb Ab Db Gb


@dataclass(frozen=True)
class Note:
    start: int
    length: int
    key: int

    @property
    def end(self) -> int:
        return self.start + self.length


@dataclass
class Chord:
    root: int  # pitch class
    quality: str
    bass: int  # pitch class of the lowest note
    pcs: frozenset[int]
    fit: float  # 0..1: how much of the sounding weight the chord's tones explain

    def name(self, flats: bool = True) -> str:
        names = FLAT if flats else SHARP
        n = names[self.root] + self.quality
        return n if self.bass == self.root else f"{n}/{names[self.bass]}"

    def tones(self) -> set[int]:
        return {(self.root + i) % 12 for i in dict(QUALITIES)[self.quality]}


def pc_name(pc: int, flats: bool = True) -> str:
    return (FLAT if flats else SHARP)[pc % 12]


def note_label(key: int, flats: bool = True) -> str:
    return f"{pc_name(key, flats)}{key // 12 - 1}"


def weights(notes: list[Note], a: int, b: int) -> dict[int, float]:
    """Pitch-class weights of the notes sounding in [a, b): overlap in ticks."""
    w: dict[int, float] = {}
    for n in notes:
        o = min(b, n.end) - max(a, n.start)
        if o > 0:
            w[n.key % 12] = w.get(n.key % 12, 0) + o
    return w


def name_chord(notes: list[Note], a: int, b: int) -> Chord | None:
    """The chord that best explains the notes sounding in [a, b), or None when fewer than two pitch classes sound."""
    w = weights(notes, a, b)
    sounding = [n for n in notes if min(b, n.end) - max(a, n.start) > 0]
    if len(w) < 2 or not sounding:
        return None
    bass = min(sounding, key=lambda n: (n.key, n.start)).key % 12
    total = sum(w.values())
    best: tuple[float, int, int, str, tuple[int, ...]] | None = None
    for root in range(12):
        for order, (suffix, ivs) in enumerate(QUALITIES):
            tones = {(root + i) % 12 for i in ivs}
            explained = sum(v for pc, v in w.items() if pc in tones) / total
            missing = sum(1 for t in tones if t not in w)
            # explain the most sound with the fewest tones nobody plays; prefer a root in the bass, then simpler names
            score = explained - 0.18 * missing - 0.02 * len(tones) + (0.05 if root == bass else 0) + (0.03 if root in w else -0.2)
            cand = (score, -order, root, suffix, ivs)
            if best is None or cand[:2] > best[:2]:
                best = cand
    assert best is not None
    _, _, root, suffix, ivs = best
    tones = {(root + i) % 12 for i in ivs}
    return Chord(root, suffix, bass, frozenset(w), round(sum(v for pc, v in w.items() if pc in tones) / total, 3))


def onset_groups(notes: list[Note], tolerance: int) -> list[tuple[int, list[Note]]]:
    """Notes that start together (within `tolerance` ticks, e.g. a strum), by start."""
    groups: list[tuple[int, list[Note]]] = []
    for n in sorted(notes, key=lambda n: n.start):
        if groups and n.start - groups[-1][0] <= tolerance:
            groups[-1][1].append(n)
        else:
            groups.append((n.start, [n]))
    return groups


def segments(notes: list[Note], length: int, bar: int, ppq: int, window: str = "auto") -> list[tuple[int, int]]:
    """Time spans to name chords in. window="auto": at chord attacks (three or more notes starting together) when
    most attacks are chords, else per bar; "bar", "half" (half bars) or "beat" for fixed windows."""
    if not notes:
        return []
    end = max(length, max(n.end for n in notes))
    groups = onset_groups(notes, ppq // 16)
    chordal = sum(1 for _, g in groups if len(g) >= 3) >= max(1, len(groups) // 2)
    if window == "auto" and chordal:
        starts = [t for t, g in groups if len(g) >= 3]
        if starts[0] > 0 and any(n.start < starts[0] for n in notes):
            starts.insert(0, 0)
        return [(a, b) for a, b in zip(starts, starts[1:] + [end]) if b > a]
    step = {"bar": bar, "half": bar // 2, "beat": ppq}.get(window, bar)
    return [(a, min(a + step, end)) for a in range(0, end, step)]


def detect_key(notes: list[Note]) -> tuple[int, str, float]:
    """(tonic pitch class, "major" or "minor", correlation) by Krumhansl-Schmuckler over duration weights."""
    w = [0.0] * 12
    for n in notes:
        w[n.key % 12] += n.length
    if not any(w):
        return 0, "major", 0.0

    def corr(x: list[float], y: list[float]) -> float:
        mx, my = sum(x) / 12, sum(y) / 12
        num = sum((a - mx) * (b - my) for a, b in zip(x, y))
        den = (sum((a - mx) ** 2 for a in x) * sum((b - my) ** 2 for b in y)) ** 0.5
        return num / den if den else 0.0

    best = (-2.0, 0, "major")
    for tonic in range(12):
        for mode, prof in (("major", MAJOR_PROFILE), ("minor", MINOR_PROFILE)):
            rotated = [prof[(pc - tonic) % 12] for pc in range(12)]
            c = corr(w, rotated)
            if c > best[0]:
                best = (c, tonic, mode)
    return best[1], best[2], round(best[0], 3)


def uses_flats(tonic: int, mode: str) -> bool:
    major = tonic if mode == "major" else (tonic + 3) % 12
    return major in FLAT_MAJORS


def roman(chord: Chord, tonic: int, mode: str) -> str:
    """The chord's Roman numeral in the key: case for major/minor, b/# for roots outside the scale, the quality's
    suffix kept (vi7, Vsus4, bVII, ii7b5), and the bass as a slash when it is not the root (I/3 style: V/B)."""
    scale = MAJOR_SCALE if mode == "major" else MINOR_SCALE
    rel = (chord.root - tonic) % 12
    if rel in scale:
        prefix, degree = "", scale.index(rel)
    else:  # a borrowed or chromatic root: name it from the scale degree a half step above (bVI) or below (#IV)
        above = (rel + 1) % 12
        prefix, degree = ("b", scale.index(above)) if above in scale else ("#", scale.index((rel - 1) % 12))
    numeral = NUMERALS[degree]
    q = chord.quality
    minorish = q.startswith("m") and not q.startswith("maj") or q.startswith("dim")
    numeral = numeral.lower() if minorish else numeral
    suffix = {"m": "", "m7": "7", "m6": "6", "m9": "9", "madd9": "add9", "mMaj7": "maj7", "dim": "°", "dim7": "°7",
              "m7b5": "ø7", "aug": "+"}.get(q, q)
    out = prefix + numeral + suffix
    if chord.bass != chord.root:
        out += "/" + pc_name(chord.bass, uses_flats(tonic, mode))
    return out


def chord_role(pc: int, chord: Chord) -> str | None:
    """How pitch class `pc` relates to `chord`: root, 3rd, 5th, 7th, 9th/2nd, 4th (sus), 6th, or None (not in it)."""
    if pc not in chord.tones():
        return None
    return {0: "root", 3: "3rd", 4: "3rd", 6: "5th", 7: "5th", 8: "5th", 10: "7th", 11: "7th", 9: "6th",
            2: "9th", 1: "b9", 5: "4th"}.get((pc - chord.root) % 12, "tone")
