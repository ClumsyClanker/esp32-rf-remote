#!/usr/bin/env python3
"""Turn recorded remote presses into ESPHome buttons.

Turn on "Learning mode", then record one file per button. Press the button 10 times in a row,
about a second apart:

    mkdir -p captures
    PYTHONUNBUFFERED=1 esphome logs rf-controller.yaml --device OTA | tee captures/light.txt
    python3 tools/analyze_captures.py captures/*.txt

The file name is the button name. Instead of the log you can paste the values of the
"Last RF code" sensor from Home Assistant, one per line. To keep several buttons in one file,
put a line "# button: NAME" before each one's presses.

For each button it says whether the code is fixed or changes, shows the bits that change, and
prints the YAML to put under `button:` in my-buttons.yaml.
"""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from statistics import median

MIN_PRESSES = 5
PRESS_GAP_MS = 400  # frames closer together than this belong to one press, as in the YAML
RAW_GAP_US = 10000
ANSI = re.compile(r"\x1b\[[0-9;]*m")
NO_TIMINGS = """\
  Pulse length not in this recording, using 350. Try 250 to 400 if needed. If the device
  still doesn't react, record the ESPHome log instead: it also shows other kinds of timings."""
BUTTON = re.compile(r"^#\s*button:\s*(.+?)\s*$", re.I)
PRESS = re.compile(r"press (\d+) protocol (\d+) code 0x([0-9a-f]+)", re.I)
FRAME = re.compile(r"Received RCSwitch Raw: protocol=(\d+) data='([01]+)'")
RAW = re.compile(r"raw t=(\d+) n=(\d+) from=(\d+):((?: -?\d+)+)")


def by_press(frames):
    """Split a list of (time in ms, ...) into one list per press."""
    presses, last = [], None
    for frame in frames:
        if last is None or not 0 <= frame[0] - last <= PRESS_GAP_MS:
            presses.append([])
        presses[-1].append(frame)
        last = frame[0]
    return presses


def without_first_sync(timings):
    """Drop a sync at the start. It is only there if its silence is shorter than `idle`."""
    first_bits = [abs(v) for v in timings[2:10]]
    if first_bits and abs(timings[1]) > 1.5 * max(first_bits):
        return timings[2:]
    return timings


class Recording:
    """Everything heard for one button."""

    def __init__(self, name):
        self.name = name
        self.presses = []  # one dict per press: number, codes seen, bit strings seen
        self.raw = []  # complete raw frames as (time in ms, timings)
        self.decoded = set()  # which of those ESPHome decoded, as places in the list
        self.missed_start = False
        self._partial = []

    def add(self, line):
        if m := PRESS.search(line):
            number, protocol, code = int(m[1]), int(m[2]), int(m[3], 16)
            if not self.presses or self.presses[-1]["number"] != number:
                self.presses.append({"number": number, "codes": [], "frames": []})
            self.presses[-1]["codes"].append((protocol, code))
        elif m := FRAME.search(line):
            # ESPHome logs this line right after the raw frame it comes from.
            if self.raw and len(self.raw[-1][1]) >= 2 * len(m[2]):
                self.decoded.add(len(self.raw) - 1)
            # Frames before the first "press" line belong to a press we didn't see start.
            if self.presses:
                self.presses[-1]["frames"].append((int(m[1]), m[2]))
            else:
                self.missed_start = True
        elif m := RAW.search(line):
            size, start = int(m[2]), int(m[3])
            if start == 0:
                self._partial = []
            if start == len(self._partial):
                self._partial += [int(v) for v in m[4].split()]
                if len(self._partial) == size:
                    self.raw.append((int(m[1]), self._partial))
                    self._partial = []

    def readings(self):
        """Return ({press: code}, protocol, bits per code, whether bits is a guess).

        Only the protocol and length seen in the most presses count. A noisy receiver also
        decodes frames of other lengths, or the same frame as an inverted protocol.
        """
        in_presses, in_frames = Counter(), Counter()
        for press in self.presses:
            kinds = [(proto, len(bits)) for proto, bits in press["frames"]]
            in_presses.update(set(kinds))
            in_frames.update(kinds)
        if in_presses:
            protocol, width = max(
                in_presses, key=lambda k: (in_presses[k], in_frames[k], -k[0], k[1]))
        else:
            seen = Counter(p for press in self.presses for p in {p for p, _ in press["codes"]})
            protocol, width = max(seen, key=lambda p: (seen[p], -p)), None
        codes = {}
        for number, press in enumerate(self.presses, 1):
            if width:
                kept = [int(b, 2) for p, b in press["frames"] if (p, len(b)) == (protocol, width)]
            else:
                kept = [code for p, code in press["codes"] if p == protocol]
            if kept:
                votes = Counter(kept)
                # The first frame of a press is often damaged; on a tie take the larger code.
                codes[number] = max(votes, key=lambda c: (votes[c], c))
        if width:
            return codes, protocol, width, False
        longest = max(code.bit_length() for code in codes.values())
        width = next((w for w in (12, 24, 32, 40, 48, 64) if w >= longest), 64)
        return codes, protocol, width, True

    def raw_presses(self):
        """Return a list of (time, timings) per press, for the length seen in the most presses."""
        best = []
        for size in {len(frame) for _, frame in self.raw}:
            presses = by_press([raw for raw in self.raw if len(raw[1]) == size])
            if (len(presses), size) > (len(best), len(best[0][0][1]) if best else 0):
                best = presses
        return best

    def far_from(self, used):
        """Return the presses heard only as raw frames, none of them near the frames in `used`."""
        times = [time for time, _ in used]
        return by_press([raw for raw in self.raw
                         if all(abs(raw[0] - time) > PRESS_GAP_MS for time in times)])

    def compare_raw(self, width):
        """Do the raw frames end where the decoded bits end?

        Returns (presses whose frames do, highest number of presses with one longer length).
        """
        end = 2 * width
        fitting, longer = [], {}
        for time, timings in self.raw:
            timings = without_first_sync(timings)
            if len(timings) < end:
                continue
            # A long silence after the last bit is the sync, so the frame did end there.
            longest = max(map(abs, timings[:end]))
            if len(timings) <= end + 2 or abs(timings[end + 1]) > 1.5 * longest:
                fitting.append((time, timings))
            else:
                longer.setdefault(len(timings), []).append((time, timings))
        return by_press(fitting), max((len(by_press(f)) for f in longer.values()), default=0)


class Timing:
    """Pulse lengths of the decoded frames, or None where the recording doesn't show them."""

    def __init__(self, presses, width):
        self.pulse = self.problem = self.ratio = None
        if len(presses) < 2:
            return  # a single one may be a stray
        end = 2 * width

        def typical(measure):
            """One vote per press, so that one long press can't outweigh the others.

            None unless most presses have a value: a few may be noise.
            """
            votes = []
            for press in presses:
                values = [measure(timings) for _, timings in press]
                if values := [value for value in values if value is not None]:
                    votes.append(median(values))
            return median(votes) if 2 * len(votes) > len(presses) else None

        # Each 1:3 bit lasts 4 pulses.
        pulse = typical(lambda frame: sum(map(abs, frame[:end])) / (2 * end))
        self.pulse = round(pulse / 10) * 10

        # Protocol 1 has 1:3 bits and a sync of 1 pulse on, 31 off. ESPHome accepts it with a wide
        # tolerance and tries it first, so other remotes are also reported as protocol 1.
        self.ratio = typical(lambda frame: self.long_to_short(frame[:end]))
        if self.ratio and not 2.5 <= self.ratio <= 4.5:
            self.problem = f"its long pulses are {self.ratio:.1f} times the short ones, not 3 times"
        sync_on = typical(lambda frame: abs(frame[end]) if len(frame) > end else None)
        if sync_on and sync_on > 2.5 * pulse:
            self.problem = f"its sync starts with {sync_on:.0f} us on, not one short pulse"
        # The last value is only the receiver's idle time, not the real silence.
        sync_off = typical(lambda frame: abs(frame[end + 1]) if len(frame) > end + 2 else None)
        if sync_off and sync_off < 15 * pulse:
            self.problem = f"its sync has {sync_off:.0f} us off, not 31 short pulses"

    @staticmethod
    def long_to_short(bits):
        """How many times longer the long pulses are, or None if the frame lacks a kind."""
        # Receivers make "on" longer and "off" shorter, or the reverse. Averaging both undoes it.
        lengths = {(on, long): [] for on in (True, False) for long in (True, False)}
        for on, off in zip(map(abs, bits[0::2]), map(abs, bits[1::2])):
            lengths[True, on > off].append(on)
            lengths[False, on <= off].append(off)
        if not all(lengths.values()):
            return None
        middle = {kind: median(values) for kind, values in lengths.items()}
        return (middle[True, True] + middle[False, True]) / (
            middle[True, False] + middle[False, False])


def load(paths):
    recordings = {}
    for path in paths:
        name, found = path.stem, False
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = ANSI.sub("", line)
            if not line.strip():
                continue
            found = True
            if m := BUTTON.match(line):
                name = m[1]
            rec = recordings.setdefault((path, name), Recording(name))
            if not m:
                rec.add(line)
        if not found:
            recordings[path, name] = Recording(name)
    return recordings.values()


def bits_of(code, width):
    return f"{code:0{width}b}"


def xor_digits(code):
    total = 0
    while code:
        total ^= code & 0xF
        code >>= 4
    return total


def find_counter(codes, changed, first_bit):
    """Return (lowest bit, size) of a field that goes up by one per press, or None."""
    top = changed.bit_length()
    best = None
    for low in range(first_bit, top):
        for size in range(2, min(8, top - low) + 1):
            values = [(c >> low) & ((1 << size) - 1) for c in codes]
            steps = [(b - a) % (1 << size) for a, b in zip(values, values[1:])]
            # One missed press is fine; a field that sometimes stands still is not a counter.
            if 0 in steps or steps.count(1) < len(steps) - 1 or len(set(values)) < 3:
                continue
            if best is None or size > best[1]:
                best = (low, size)
    return best


class Changes:
    """What changes between the codes of consecutive presses."""

    def __init__(self, codes, protocol, width):
        self.codes = codes
        self.bits = 0
        for code in codes:
            self.bits |= code ^ codes[0]
        checks = {xor_digits(code) for code in codes}
        self.check = checks.pop() if len(checks) == 1 else None
        # A check digit follows the counter and can look like one, so skip it when there is one.
        self.counter = find_counter(codes, self.bits, 0 if self.check is None else 4)
        self.has_long_counter = self.counter is not None and self.counter[1] >= 4
        # The example layout: 3-bit counter in bits 4 to 6, check in bits 0 to 3, rest stable.
        self.fits_example = (width == 32 and protocol == 1 and self.check is not None
                             and self.counter in ((4, 2), (4, 3)) and not self.bits & ~0x7F)
        # Only a 7 followed by a 0 proves the counter's size: a shorter counter never reaches 7
        # and a longer one carries into bit 7.
        counts = [(code >> 4) & 7 for code in codes]
        self.wraps = (7, 0) in zip(counts, counts[1:])


def numbers(presses):
    return ", ".join(map(str, sorted(presses)))


def sizes(presses):
    """The frame lengths in these presses, as text."""
    return numbers({len(timings) for press in presses for _, timings in press}) + " pulses"


def yaml_button(name, action):
    # json.dumps quotes the name, so "on" or "fan: high" stay plain text.
    name = json.dumps(name, ensure_ascii=False)
    lines = ["- platform: template", f"  name: {name}", "  on_press:", *action]
    return "\n".join("  " + line for line in lines)


def yaml_fixed(name, bits, protocol, pulse):
    if protocol == 1:
        return yaml_button(name, [
            "    - script.execute:",
            "        id: send_frame",
            f'        code: "{bits}"',
            f"        pulse_us: {pulse or 350}",
        ])
    return yaml_button(name, [
        "    - remote_transmitter.transmit_rc_switch_raw:",
        f'        code: "{bits}"',
        f"        protocol: {protocol}",
        "        repeat:",
        "          times: 6",
        "          wait_time: 0s",
    ])


def report_dropped(rec, readings):
    """Name the presses that don't count: decoded as something else, or not decoded."""
    if rec.missed_start:
        print("  The recording starts in the middle of a press. Ignored that one.")
    if skipped := set(range(1, len(rec.presses) + 1)) - set(readings):
        print(f"  Ignored press {numbers(skipped)}: another length or protocol, probably noise.")


def report_decoded(rec, readings, protocol, width, guessed, timing):
    print(f"  {len(rec.presses)} presses, {width} bits" + (" (guessed)" if guessed else ""))
    if guessed:
        print("  Home Assistant values don't show leading zeros. Check the length against the")
        print("  data='...' line in the ESPHome log before you trust the code below.")
    report_dropped(rec, readings)
    undecoded = rec.far_from([rec.raw[place] for place in rec.decoded])
    if undecoded and not guessed:  # pasted values don't say which raw frames were decoded
        print(f"  Ignored {len(undecoded)} press(es) that ESPHome didn't decode "
              f"({sizes(undecoded)}).")

    codes = list(readings.values())
    pulse = timing.pulse
    problem = timing.problem if protocol == 1 else None
    if problem:
        print("  ESPHome calls this protocol 1, but the timings are not protocol 1:")
        print(f"  {problem}. A button for protocol 1 would")
        print("  send the wrong signal, so none is printed.")
    ranking = Counter(codes).most_common()
    code, votes = ranking[0]
    if votes >= MIN_PRESSES and votes / len(codes) >= 0.7:
        odd = {n for n, c in readings.items() if c != code}
        # Noise rarely gives the same wrong code twice, so then there may be a second real code.
        if len(odd) > len(codes) * 0.2 or len(ranking) > 1 and ranking[1][1] > 1:
            print(f"  LOOKS FIXED, but press {numbers(odd)} gave another code. Candidate:")
            print(f"  code: {bits_of(code, width)}, protocol {protocol}")
            print("  Record 10 presses of this one button again to be sure.")
            return
        print("  FIXED: the code is the same on every press.")
        if odd:
            print(f"  Ignored press {numbers(odd)}: a different code, probably noise.")
        print(f"  code: {bits_of(code, width)}, protocol {protocol}")
        if problem:
            print("  Replay the raw timings instead:")
            report_raw(rec)
            return
        if protocol == 1 and not pulse:
            print(NO_TIMINGS)
        elif protocol == 1 and not timing.ratio:
            print("  All bits are the same, so the timings can't be checked. If the button doesn't")
            print("  work, the remote may not be protocol 1.")
        print("\n" + yaml_fixed(rec.name, bits_of(code, width), protocol, pulse))
        return

    changes = Changes(codes, protocol, width)
    if not changes.fits_example and len(codes) > MIN_PRESSES:
        # One misread press can hide a clean counter: see if leaving one out reveals it.
        retries = {odd: Changes([c for n, c in readings.items() if n != odd], protocol, width)
                   for odd in readings}
        found = [odd for odd, without in retries.items() if without.fits_example]
        # Any other counter needs more presses: in a few random codes one can appear by chance.
        if not found and len(codes) >= 8 and not changes.has_long_counter:
            found = [odd for odd, without in retries.items() if without.has_long_counter]
        if found:
            print(f"  Ignored press {found[0]}: it doesn't match the others, probably noise.")
            changes = retries[found[0]]
            codes = changes.codes

    print("  CHANGES between presses. ^ marks the bits that change:")
    for c in codes:
        print(f"    {bits_of(c, width)}")
    print("    " + bits_of(changes.bits, width).replace("0", " ").replace("1", "^"))

    # One missed press gives the same code twice in a row; more than that is not taking turns.
    same_again = sum(a == b for a, b in zip(codes, codes[1:]))
    if len(ranking) == 2 and ranking[1][1] >= 2 and same_again <= 1:
        print("  TOGGLE: the remote switches between two codes. Try the first one several times:")
        print("  if the device reacts only once, it needs both in turn.")
        if problem:
            print("  To replay the raw timings, split this recording into two files, one for each")
            print("  code, and run this on both.")
            return
        if protocol == 1 and not pulse:
            print(NO_TIMINGS)
        for number, c in enumerate(dict.fromkeys(codes), 1):
            name = f"{rec.name} {number}"
            print("\n" + yaml_fixed(name, bits_of(c, width), protocol, pulse))
        return
    if not changes.counter and votes >= 2:
        print(f"  NOISY: one code came back in {votes} of {len(codes)} presses. A rolling code doesn't")
        print("  do that, so the others may be misread or from another button. Record 10 presses")
        print("  of this one button again, close to the receiver.")
        return
    many = bin(changes.bits).count("1") > 12
    if many and not changes.has_long_counter:
        print("  Many bits change with no pattern: probably a rolling code. This project can't")
        print("  send those.")
        if len(codes) < 9:
            print("  Record 9 or more presses in a row to be sure.")
        return

    if changes.counter:
        low, size = changes.counter
        print(f"  Bits {low} to {low + size - 1} go up by one per press (bit 0 is last).")
    if changes.check is not None:
        print(f"  Check digit: XOR of all hex digits is always 0x{changes.check:X}.")
    if changes.fits_example and changes.wraps:
        first = codes[0]
        button = (first >> 8) & 0xF | (0x10 if first & 0x80 else 0)
        print("  COUNTER REMOTE: same layout as send_counter_button in rf-controller.yaml.")
        if problem:
            print("  That script sends protocol 1, so its timings need changing first.")
            return
        if not pulse:
            print("  Pulse length not in this recording: keep the counter_pulse_us you have, and")
            print("  try 250 to 400 if the device doesn't react. If it still doesn't, record the")
            print("  ESPHome log instead: it also shows other kinds of timings.")
        print("  Set these under substitutions in my-buttons.yaml. All counter buttons share one")
        print("  counter_check and one counter_pulse_us, so they must fit every counter remote:\n")
        print(f'  counter_check: "0x{changes.check:X}"')
        if pulse:
            print(f'  counter_pulse_us: "{pulse}"')
        print("\n" + yaml_button(rec.name, [
            "    - script.execute:",
            "        id: send_counter_button",
            f"        remote_id: 0x{first >> 12:05X}",
            f"        btn: 0x{button:X}",
        ]))
    elif changes.fits_example and (changes.counter == (4, 3) or len(codes) < 9):
        print("  LOOKS LIKE A COUNTER, but this recording doesn't show it going from 7 back to 0.")
        print("  Record 9 or more presses in a row, without gaps, and run this again.")
    elif changes.counter:
        print("  LOOKS LIKE A COUNTER, but not the one send_counter_button builds. Record 9 or")
        print("  more presses in a row to be sure, then adapt that script (AGENTS.md says how).")
        if many:
            print("  Many other bits change too. If they are no checksum you can work out, it is a")
            print("  rolling code, which this project can't send.")
    else:
        print("  No simple counter found. Record 9 or more presses in a row and look again; if")
        print("  the changes still look random, it is probably a rolling code.")


def report_raw(rec):
    presses = rec.raw_presses()
    others = rec.far_from([raw for press in presses for raw in press])
    presses = [[timings for _, timings in press] for press in presses]
    print(f"  Raw frames: {len(presses)} separate press(es) of {len(presses[0][0])} pulses.")
    if others:
        print(f"  Ignored {len(others)} press(es) of another length ({sizes(others)}).")
    if len(presses) < MIN_PRESSES:
        print(f"  NOT ENOUGH: record at least {MIN_PRESSES} separate presses, 10 is better.")
        return
    # Each press gets one vote, however many frames it repeated. It agrees if any of its frames
    # matches the typical one: the first frame of a press is often damaged.
    per_press = [[median(pulse) for pulse in zip(*frames)] for frames in presses]
    typical = [round(median(pulse)) for pulse in zip(*per_press)]
    odd = [
        number for number, frames in enumerate(presses, 1)
        if not any(all(abs(v - t) <= max(150, abs(t) * 0.4) for v, t in zip(frame, typical))
                   for frame in frames)
    ]
    if len(presses) - len(odd) < MIN_PRESSES or len(odd) > len(presses) * 0.2:
        print(f"  DIFFERS: {len(odd)} press(es) don't match the others.")
        print("  That is noise, a counter or a rolling code. Raw replay is unlikely to work.")
        return
    print("  FIXED: the same timings on every press.")
    if odd:
        print(f"  Ignored press {numbers(odd)}: different timings, probably noise.")
    if typical[-1] < 0:
        typical.pop()
    # Stay inside the limits of send_raw: 400 timings, 2000 with repeats, 1 second in total.
    burst = sum(map(abs, typical)) + RAW_GAP_US
    repeats = min(6, 1_000_000 // burst, 2000 // len(typical))
    if len(typical) > 400 or repeats < 1:
        print("  It is too long for send_raw.")
        return
    print("  Send it from Home Assistant with:")
    print("\n  action: esphome.rf_controller_send_raw\n  data:")
    print(f"    timings: {typical}")
    print(f"    gap_us: {RAW_GAP_US}  # a guess: the recording doesn't show the real gap")
    print(f"    repeats: {repeats}")


def report(rec):
    print(f"\n{rec.name}")
    raw = rec.raw_presses()
    if rec.presses:
        readings, protocol, width, guessed = rec.readings()
        fitting, longer = rec.compare_raw(width)
        # A length seen in one press, or in few compared to the other one, is a stray.
        few, most = sorted((len(fitting), longer))
        if not guessed and few >= 2 and 4 * few >= most:
            print(f"  MIXED: ESPHome decoded {width} bits. The raw frame ends there in {len(fitting)}")
            print(f"  press(es), but is longer in {longer}. Record 10 presses of this one button")
            print("  again, close to the receiver.")
            report_dropped(rec, readings)
            return
        cut = not guessed and longer >= 2 and longer > len(fitting)
        # A few decoded presses among many raw ones are strays, not the remote's real code.
        if len(readings) >= MIN_PRESSES and 2 * len(readings) >= len(raw) and not cut:
            report_decoded(rec, readings, protocol, width, guessed, Timing(fitting, width))
            return
        if cut:
            print(f"  ESPHome decoded only the first {width} bits of a longer frame.")
        else:
            print(f"  Only {len(readings)} decoded press(es).")
        report_dropped(rec, readings)
    if raw:
        report_raw(rec)
    elif rec.presses:
        print(f"  NOT ENOUGH: record at least {MIN_PRESSES} separate presses, 10 is better.")
    else:
        print("  Nothing recorded for this button. Is learning mode on?")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("files", nargs="+", type=Path, help="recordings, one per button")
    args = parser.parse_args()
    for path in args.files:
        if not path.is_file():
            sys.exit(f"No such file: {path}")

    for rec in load(args.files):
        report(rec)
    print("\nKeep your recordings and codes private: anyone who has them can run your devices.")


if __name__ == "__main__":
    main()
