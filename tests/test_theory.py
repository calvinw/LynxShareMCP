"""theory.py without LYNX: chord names, chord segments, key and Roman numerals."""

from lynx_share_mcp.theory import Note, chord_role, detect_key, name_chord, roman, segments

PPQ, BAR = 960, 3840


def chord(keys, start=0, length=BAR):
    return [Note(start, length, k) for k in keys]


def named(keys):
    c = name_chord(chord(keys), 0, BAR)
    return c.name() if c else None


def test_triads_sevenths_and_inversions():
    assert named([60, 64, 67]) == "C"
    assert named([57, 60, 64]) == "Am"
    assert named([55, 59, 62, 65]) == "G7"
    assert named([60, 64, 67, 71]) == "Cmaj7"
    assert named([52, 60, 67]) == "C/E"  # first inversion, no repeated root
    assert named([62, 65, 69, 72]) == "Dm7"
    assert named([59, 62, 65]) == "Bdim"
    assert named([60]) is None


def test_song_for_you_loop():
    """FL Studio's "Song For You" demo: DX10 Chords, the 4-bar loop (each chord as voiced there)."""
    assert named([46, 53, 56, 61]) == "Bbm7"
    assert named([44, 51, 56, 61]) == "Absus4"
    assert named([41, 48, 56, 60]) == "Fm"
    assert named([42, 49, 56, 61]) == "Gbsus2"


def test_segments_follow_chord_attacks():
    # chords pushed a beat early: 3 beats, then 5 beats, as in the demo
    notes = chord([46, 53, 56, 61], 0, 3 * PPQ) + chord([44, 51, 56, 61], 3 * PPQ, 5 * PPQ)
    assert segments(notes, 2 * BAR, BAR, PPQ) == [(0, 3 * PPQ), (3 * PPQ, 2 * BAR)]
    # a melody (one note at a time) is read per bar
    melody = [Note(i * PPQ, PPQ, 60 + i) for i in range(8)]
    assert segments(melody, 2 * BAR, BAR, PPQ) == [(0, BAR), (BAR, 2 * BAR)]
    assert len(segments(melody, 2 * BAR, BAR, PPQ, "beat")) == 8


def test_key_and_roman_numerals():
    loop = (chord([46, 53, 56, 61], 0) + chord([44, 51, 56, 61], BAR) + chord([41, 48, 56, 60], 2 * BAR)
            + chord([42, 49, 56, 61], 3 * BAR))
    tonic, mode, _ = detect_key(loop)
    assert (tonic, mode) in ((1, "major"), (10, "minor"))  # Db major / its relative Bb minor
    romans = [roman(name_chord(loop, a, a + BAR), 1, "major") for a in range(0, 4 * BAR, BAR)]
    assert romans == ["vi7", "Vsus4", "iii", "IVsus2"]
    c_major = [60, 64, 67]
    assert roman(name_chord(chord([58, 62, 65]), 0, BAR), 0, "major") == "bVII"
    assert roman(name_chord(chord([55, 59, 62, 65]), 0, BAR), 0, "major") == "V7"
    assert roman(name_chord(chord([52, 60, 67]), 0, BAR), 0, "major") == "I/E"
    assert detect_key(chord(c_major) + chord([65, 69, 72], BAR) + chord([67, 71, 74], 2 * BAR))[:2] == (0, "major")


def test_chord_roles():
    c7 = name_chord(chord([60, 64, 67, 70]), 0, BAR)
    assert [chord_role(pc, c7) for pc in (0, 4, 7, 10, 2)] == ["root", "3rd", "5th", "7th", None]
