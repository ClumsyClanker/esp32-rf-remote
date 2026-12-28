#!/usr/bin/env python3
"""Tests for analyze_captures.py on made-up recordings: python3 tools/test_analyze_captures.py

With --write-examples it rewrites the files in examples/ from the same made-up remotes.
"""

import contextlib
import io
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import analyze_captures

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
CHECK = 0x5


def counter_code(remote_id, button, counter):
    """The frame send_counter_button builds."""
    code = remote_id << 12 | (button & 0xF) << 8 | ((button & 0x10) >> 1 | counter) << 4
    return code | analyze_captures.xor_digits(code) ^ CHECK


def counter_log(counters, button=0xB, remote_id=0x12345, **kwargs):
    return log([counter_code(remote_id, button, n) for n in counters], 32, 300, **kwargs)


def timings(bits, pulse, rng, long=3, sync=None):
    out = []
    for bit in bits:
        on, off = (long, 1) if bit == "1" else (1, long)
        out += [on * pulse + rng.randint(-20, 20), -off * pulse + rng.randint(-20, 20)]
    return out + (sync or [pulse])


def raw_lines(time, values, stamp=""):
    return [f"{stamp}[D][rf:210]: raw t={time} n={len(values)} from={start}: "
            + " ".join(map(str, values[start:start + 30])) for start in range(0, len(values), 30)]


def stray(bits, time=100_000, pulse=350):
    """One raw frame with this many bits, long after the last press."""
    return "\n".join(raw_lines(time, timings("01" * (bits // 2), pulse, random.Random(9)))) + "\n"


def log(codes, width, pulse, protocol=1, seed=1, decoded=None, frames=2, first=1, **shape):
    """What `esphome logs` prints for these presses, 2 seconds apart.

    decoded: how many bits ESPHome decodes (default all, 0 for none).
    first: number of the first press. shape: long and sync, for other timings than protocol 1.
    """
    decoded = width if decoded is None else decoded
    rng = random.Random(seed)
    lines = []
    for number, code in enumerate(codes, first):
        bits = f"{code:0{width}b}"
        for frame in range(frames):
            time = number * 2000 + frame * 40
            stamp = f"[12:00:{time // 1000:02d}.{time % 1000:03d}]"
            lines += raw_lines(time, timings(bits, pulse, rng, **shape), stamp)
            if not decoded:
                continue
            heard = bits[:decoded]
            if frame == 0:
                lines.append(f"{stamp}[I][rf:180]: press {number} protocol {protocol} "
                             f"code 0x{int(heard, 2):x}")
            lines.append(f"{stamp}[I][remote.rc_switch:260]: Received RCSwitch Raw: "
                         f"protocol={protocol} data='{heard}'")
    return "\n".join(lines) + "\n"


def example_files():
    return {
        "fixed-remote/light.txt": log([0x5A5A51] * 10, 24, 350),
        "fixed-remote/fan.txt": log([0x5A5A52] * 10, 24, 350, seed=2),
        "counter-remote/light.txt": counter_log([n % 8 for n in range(5, 15)]),
        "counter-remote/dim.txt": counter_log(
            [n % 8 for n in range(3, 13)], button=0x1F, seed=2),
    }


def analyze(text):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "light.txt")
        path.write_text(text, encoding="utf-8")
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["x", str(path)]), contextlib.redirect_stdout(out):
            analyze_captures.main()
    return out.getvalue()


class FixedTest(unittest.TestCase):
    def test_fixed(self):
        out = analyze(log([0x5A5A51] * 10, 24, 350))
        self.assertIn("FIXED", out)
        self.assertIn('code: "010110100101101001010001"', out)
        self.assertIn("pulse_us: 350", out)

    def test_leading_zeros_survive(self):
        self.assertIn(f'code: "{0x00A51:024b}"', analyze(log([0x00A51] * 5, 24, 350)))

    def test_one_bad_reading(self):
        out = analyze(log([0x5A5A51] * 5 + [0x5A5A71], 24, 350))
        self.assertIn("FIXED", out)
        self.assertIn("Ignored press 6", out)

    def test_other_protocol_uses_esphome_sender(self):
        out = analyze(log([0x5A5A51] * 5, 24, 650, protocol=2))
        self.assertIn("transmit_rc_switch_raw", out)
        self.assertIn("protocol: 2", out)

    def test_home_assistant_values(self):
        out = analyze("".join(f"press {n} protocol 1 code 0x5a5a51\n" for n in range(1, 6)))
        self.assertIn("FIXED", out)
        self.assertIn("(guessed)", out)

    def test_inverted_twin_does_not_win_a_tie(self):
        # The same frames also decoded as protocol 6, whose bits start with a 1.
        out = analyze("".join(
            f"press {n} protocol {p} code 0x{code:x}\n"
            f"Received RCSwitch Raw: protocol={p} data='{code:024b}'\n"
            for n in range(1, 7) for p, code in ((1, 0x5A5A51), (6, 0xB4B4A2))))
        self.assertIn("id: send_frame", out)
        self.assertNotIn("protocol: 6", out)

    def test_toggle(self):
        out = analyze(log([0x5A5A51, 0x5A5A59] * 4, 24, 350))
        self.assertIn("TOGGLE", out)
        self.assertNotIn("rolling", out)
        self.assertIn(f"{0x5A5A51:024b}", out)
        self.assertIn(f"{0x5A5A59:024b}", out)

    def test_button_name_is_quoted(self):
        out = analyze("# button: fan: on\n" + log([0x5A5A51] * 5, 24, 350))
        self.assertIn('name: "fan: on"', out)

    def test_repeats_in_one_press_are_not_evidence(self):
        out = analyze(log([0x5A5A51], 24, 350, frames=8))
        self.assertIn("NOT ENOUGH", out)
        self.assertNotIn("FIXED", out)

    def test_two_codes_in_blocks_are_not_a_toggle(self):
        out = analyze(log([0x5A5A51] * 5 + [0x5A5A59] * 5, 24, 350))
        self.assertNotIn("TOGGLE", out)
        self.assertIn("NOISY", out)
        self.assertNotIn("platform: template", out)

    def test_toggle_with_one_missed_press(self):
        a, b = 0x5A5A51, 0x5A5A59
        self.assertIn("TOGGLE", analyze(log([a, b, a, a, b, a, b], 24, 350)))

    def test_repeated_second_code_is_only_a_candidate(self):
        out = analyze(log([0x5A5A51] * 7 + [0x5A5A59] * 3, 24, 350))
        self.assertIn("LOOKS FIXED", out)
        self.assertNotIn("FIXED: ", out)
        self.assertIn("8, 9, 10", out)
        self.assertNotIn("platform: template", out)

    def test_misread_presses_are_noise_not_a_rolling_code(self):
        codes = [0x5A5A51] * 6 + [0x123456, 0xFEDCBA, 0x0F1E2D, 0xC3A596]
        out = analyze(log(codes, 24, 350))
        self.assertIn("NOISY", out)
        self.assertIn("6 of 10", out)
        self.assertNotIn("probably a rolling code", out)
        self.assertNotIn("platform: template", out)

    def test_emoji_name(self):
        out = analyze("# button: Fan \U0001f300\n" + log([0x5A5A51] * 5, 24, 350))
        self.assertIn('name: "Fan \U0001f300"', out)

    def test_empty_file(self):
        for text in ("", "\n\n"):
            out = analyze(text)
            self.assertIn("\nlight\n", out)
            self.assertIn("learning mode", out)

    def test_no_bogus_button_before_the_first_name(self):
        out = analyze("\n# button: fan\n" + log([0x5A5A51] * 5, 24, 350))
        self.assertNotIn("Nothing recorded", out)

    def test_undecoded_presses_are_counted(self):
        out = analyze(log([0x5A5A51] * 6, 24, 350)
                      + log([0x5A5A51] * 2, 24, 350, decoded=0, first=7))
        self.assertIn("id: send_frame", out)
        self.assertIn("Ignored 2 press(es) that ESPHome didn't decode (49 pulses)", out)

    def test_recording_that_starts_mid_press(self):
        out = analyze("Received RCSwitch Raw: protocol=1 data='010110100101101001010001'\n"
                      + log([0x5A5A51] * 6, 24, 350))
        self.assertIn("starts in the middle of a press", out)


class TimingTest(unittest.TestCase):
    """Remotes that ESPHome reports as protocol 1 although their timings differ."""

    def assert_raw_instead(self, out):
        self.assertIn("not protocol 1", out)
        self.assertNotIn("platform: template", out)

    def test_protocol_5(self):
        out = analyze(log([0x5A5A51] * 10, 24, 500, long=2, sync=[3000, -6000]))
        self.assert_raw_instead(out)
        self.assertIn("rf_controller_send_raw", out)

    def test_bit_shape_alone(self):
        self.assert_raw_instead(analyze(log([0x5A5A51] * 10, 24, 500, long=2)))

    def test_sync_alone(self):
        for sync in ([3000, -6000], [380, -2280, 380, -1140, 380, -6000]):
            self.assert_raw_instead(analyze(log([0x5A5A51] * 10, 24, 380, sync=sync)))

    def test_real_frame_end_and_stretched_pulses(self):
        # The receiver ends each frame with its idle time, and makes "on" longer and "off" shorter.
        for stretch in (0, 100):
            text = log([0x5A5A51] * 10, 24, 350, sync=[350, -6000 - stretch])
            lines = []
            for line in text.splitlines():
                head, mark, values = line.partition("from=")
                if mark:
                    start, *numbers = values.split()
                    values = " ".join([start] + [str(int(n) + stretch) for n in numbers])
                lines.append(head + mark + values)
            out = analyze("\n".join(lines))
            self.assertIn("id: send_frame", out)
            self.assertIn("pulse_us: 350", out)

    def test_one_long_press_does_not_set_the_pulse_length(self):
        # A neighbor holds another button for 50 frames before the 10 real presses.
        held = log([0x3C0F5A], 24, 450, frames=50, first=1)
        real = log([0x5A5A51] * 10, 24, 300, frames=4, first=3)
        out = analyze(held + real)
        self.assertIn("FIXED", out)
        self.assertIn("pulse_us: 300", out)

    def test_one_noise_spike_in_a_sync_does_not_refuse_a_recording(self):
        lines = log([0x5A5A51] * 10, 24, 350).splitlines()
        at = next(i for i, line in enumerate(lines) if "n=49 from=30" in line)
        lines[at - 1] = lines[at - 1].replace("n=49", "n=52")
        lines[at] = lines[at].replace("n=49", "n=52") + " -3000 200 -6000"
        out = analyze("\n".join(lines))
        self.assertNotIn("not protocol 1", out)
        self.assertIn("send_frame", out)

    def test_a_code_of_equal_bits_warns_that_the_timings_are_unproven(self):
        for code in (0, 0xFFFFFF):
            out = analyze(log([code] * 10, 24, 500, long=2))
            self.assertIn("can't be checked", out)
        self.assertNotIn("can't be checked", analyze(log([0x5A5A51] * 10, 24, 350)))

    def test_short_changing_recording_asks_for_more_presses(self):
        rng = random.Random(3)
        out = analyze(log([rng.getrandbits(32) for _ in range(6)], 32, 300))
        self.assertIn("Record 9 or more presses", out)

    def test_pasted_counter_says_the_timings_are_unknown(self):
        codes = [counter_code(0x12345, 0xB, n % 8) for n in range(5, 15)]
        out = analyze("\n".join(f"press {n} protocol 1 code 0x{c:x}"
                                for n, c in enumerate(codes, 1)))
        self.assertIn("COUNTER REMOTE", out)
        self.assertIn("other kinds of timings", out)

    def test_pasted_values_say_the_timings_are_unknown(self):
        out = analyze("\n".join(f"press {n} protocol 1 code 0x5a5a51" for n in range(1, 11)))
        self.assertIn("record the ESPHome log instead", out)

    def test_toggle_and_counter_get_no_button(self):
        self.assert_raw_instead(analyze(log([0x5A5A51, 0x5A5A59] * 4, 24, 500, long=2)))
        codes = [counter_code(0x12345, 0xB, n % 8) for n in range(5, 15)]
        self.assert_raw_instead(analyze(log(codes, 32, 500, long=2)))


class CounterTest(unittest.TestCase):
    def assert_no_builder(self, out):
        self.assertIn("LOOKS LIKE A COUNTER", out)
        self.assertNotIn("id: send_counter_button", out)

    def test_wrap_seen(self):
        out = analyze(counter_log([5, 6, 7, 0, 1, 2, 3, 4, 5, 6]))
        self.assertIn("COUNTER REMOTE", out)
        for expected in ('counter_check: "0x5"', 'counter_pulse_us: "300"',
                         "remote_id: 0x12345", "btn: 0xB"):
            self.assertIn(expected, out)
        # Two spaces, as in my-buttons.example.yaml.
        self.assertIn('\n  counter_check: "0x5"\n  counter_pulse_us: "300"\n', out)
        self.assertIn("share", out)

    def test_unknown_pulse_length(self):
        lines = counter_log([5, 6, 7, 0, 1, 2, 3, 4, 5, 6]).splitlines()
        out = analyze("\n".join(line for line in lines if " raw t=" not in line))
        self.assertIn("COUNTER REMOTE", out)
        self.assertNotIn('counter_pulse_us: "', out)
        self.assertIn("Pulse length not in this recording", out)

    def test_counter_with_a_checksum(self):
        # An 8-bit counter and an 8-bit checksum: 16 bits change, but it is not random.
        codes = [0x1234 << 16 | n << 8 | (n * 37 ^ 0x5A) & 0xFF
                 for n in (250, 251, 252, 253, 254, 255, 0, 1, 2, 3)]
        out = analyze(log(codes, 32, 300))
        self.assert_no_builder(out)
        self.assertIn("Bits 8 to 15 go up by one per press", out)
        self.assertNotIn("Many bits change with no pattern", out)

    def test_counter_with_a_checksum_and_one_misread_press(self):
        codes = [0x1234 << 16 | n << 8 | (n * 37 ^ 0x5A) & 0xFF
                 for n in (250, 251, 252, 253, 254, 255, 0, 1, 2, 3)]
        codes[4] ^= 1 << 8
        out = analyze(log(codes, 32, 300))
        self.assert_no_builder(out)
        self.assertIn("Ignored press 5", out)
        self.assertIn("Bits 8 to 15 go up by one per press", out)
        self.assertNotIn("Many bits change with no pattern", out)

    def test_random_codes_never_become_a_counter(self):
        for seed in range(200):
            rng = random.Random(seed)
            out = analyze(log([rng.getrandbits(32) for _ in range(10)], 32, 300))
            self.assertIn("probably a rolling code", out)

    def test_flag_and_missed_press(self):
        out = analyze(counter_log([5, 6, 7, 0, 1, 3, 4], button=0x1F, remote_id=0xABCDE))
        self.assertIn("COUNTER REMOTE", out)
        self.assertIn("btn: 0x1F", out)

    def test_noise_press_of_another_length(self):
        # Press 4 is noise with 24 bits in the middle of a clean counter recording.
        lines = counter_log([5, 6, 7, 7, 0, 1, 2, 3, 4, 5]).splitlines()
        noise = ["press 4 protocol 1 code 0x3c0f5a",
                 f"Received RCSwitch Raw: protocol=1 data='{0x3C0F5A:024b}'"]
        lines = [line for line in lines if not line.startswith("[12:00:08")]
        at = next(i for i, line in enumerate(lines) if line.startswith("[12:00:10"))
        out = analyze("\n".join(lines[:at] + noise + lines[at:]))
        self.assertIn("COUNTER REMOTE", out)
        self.assertIn("Ignored press 4", out)

    def test_one_misread_press(self):
        codes = [counter_code(0x12345, 0xB, n) for n in (5, 6, 7, 0, 1, 2, 3, 4)]
        codes[5] ^= 0x00F00100
        out = analyze(log(codes, 32, 300))
        self.assertIn("COUNTER REMOTE", out)
        self.assertIn("Ignored press 6", out)

    def test_no_wrap_is_only_a_candidate(self):
        out = analyze(counter_log([0, 1, 2, 3, 4, 5, 6]))
        self.assert_no_builder(out)
        self.assertIn("Record 9 or more presses in a row", out)

    def test_two_bit_counter(self):
        self.assert_no_builder(analyze(counter_log([0, 1, 2, 3, 0])))

    def test_two_bit_counter_over_two_cycles(self):
        for cycles in (2, 3):
            self.assert_no_builder(analyze(counter_log([0, 1, 2, 3] * cycles)))

    def test_four_bit_counter(self):
        self.assert_no_builder(analyze(counter_log([5, 6, 7, 8, 9, 10, 11, 12, 13, 14])))

    def test_rolling(self):
        rng = random.Random(7)
        out = analyze(log([rng.getrandbits(32) | 1 << 31 for _ in range(6)], 32, 350))
        self.assertIn("rolling code", out)
        self.assertNotIn("platform: template", out)


class RawTest(unittest.TestCase):
    def test_fixed(self):
        out = analyze(log([0x5A5A51] * 10, 24, 350, decoded=0))
        self.assertIn("10 separate press(es)", out)
        self.assertIn("rf_controller_send_raw", out)

    def test_repeats_in_one_press_are_not_evidence(self):
        out = analyze(log([0x5A5A51], 24, 350, decoded=0, frames=8))
        self.assertIn("NOT ENOUGH", out)
        self.assertNotIn("FIXED", out)

    def test_one_noisy_press(self):
        out = analyze(log([0x5A5A51] * 6 + [0x5A5A71] + [0x5A5A51] * 3, 24, 350, decoded=0))
        self.assertIn("FIXED", out)
        self.assertIn("Ignored press 7", out)

    def test_damaged_first_frame_of_each_press(self):
        lines = log([0x5A5A51] * 6, 24, 350, decoded=0, frames=3).splitlines()
        # Stretch the first pulse of the first frame of every press.
        lines = [line.replace("from=0: ", "from=0: 9") if ".000]" in line else line
                 for line in lines]
        self.assertIn("FIXED", analyze("\n".join(lines)))

    def test_twelve_bit_remote(self):
        out = analyze(log([0xA51] * 10, 12, 350, decoded=0))
        self.assertIn("10 separate press(es) of 25 pulses", out)
        self.assertIn("rf_controller_send_raw", out)

    def test_changing_code(self):
        out = analyze(log([0x5A5A51 + n for n in range(8)], 24, 350, decoded=0))
        self.assertIn("DIFFERS", out)
        self.assertNotIn("rf_controller_send_raw", out)

    def test_stray_decoded_frame_does_not_hide_raw(self):
        out = analyze(log([0x5A5A51] * 10, 24, 350, decoded=0)
                      + "press 1 protocol 4 code 0x1f\n"
                      + "Received RCSwitch Raw: protocol=4 data='00011111'\n")
        self.assertIn("10 separate press(es)", out)
        self.assertIn("rf_controller_send_raw", out)

    def test_decoded_prefix_is_not_the_whole_code(self):
        # The first 16 bits stay the same, the 8 after them change.
        out = analyze(log([0x5A5A00 + 37 * n for n in range(6)], 24, 350, decoded=16))
        self.assertIn("only the first 16 bits", out)
        self.assertNotIn("FIXED", out)

    def test_one_stray_frame_does_not_confirm_a_prefix(self):
        out = analyze(log([0x5A5A51] * 10, 24, 350, decoded=16) + stray(16))
        self.assertIn("only the first 16 bits", out)
        self.assertNotIn("id: send_frame", out)
        self.assertIn("Ignored 1 press(es) of another length (33 pulses)", out)

        codes = [0x5A5A5100 + 37 * n % 256 for n in range(20)]
        out = analyze(log(codes, 32, 350, decoded=24) + stray(24))
        self.assertIn("only the first 24 bits", out)
        self.assertNotIn("FIXED", out)

    def decoded_only(self, count):
        lines = log([0x5A5A51] * count, 24, 350).splitlines()
        return "\n".join(line for line in lines if " raw t=" not in line) + "\n"

    def test_one_noise_frame_does_not_cut_a_clean_recording(self):
        for bits in (12, 32):
            out = analyze(self.decoded_only(6) + stray(bits))
            self.assertIn("FIXED", out)
            self.assertIn('code: "010110100101101001010001"', out)
            self.assertIn(f"({2 * bits + 1} pulses)", out)

    def test_pulse_length_is_not_taken_from_a_stray(self):
        out = analyze(self.decoded_only(6) + stray(24, pulse=600))
        self.assertIn("pulse_us: 350", out)
        self.assertIn("Pulse length not in this recording", out)

    def test_two_real_frame_lengths(self):
        out = analyze(log([0x5A5A51] * 6, 24, 350)
                      + log([0x5A5A5100] * 6, 32, 350, decoded=24, first=7))
        self.assertIn("MIXED", out)
        self.assertIn("Record 10 presses", out)
        self.assertNotIn("platform: template", out)
        self.assertNotIn("rf_controller_send_raw", out)

    def test_leading_sync_inside_the_frame(self):
        # A short sync (380 on, 2280 off) doesn't end the recording, so frames run together.
        rng = random.Random(3)
        bits = f"{0x5A5A51:024b}"
        frame = [380, -2280, *timings(bits, 380, rng)[:-1]]
        text = ""
        for number in range(1, 7):
            text += "\n".join([*raw_lines(number * 2000, frame * 3 + [380]),
                               f"press {number} protocol 4 code 0x5a5a51",
                               f"Received RCSwitch Raw: protocol=4 data='{bits}'"]) + "\n"
        out = analyze(text)
        self.assertIn("protocol: 4", out)
        self.assertNotIn("only the first", out)


class ExampleTest(unittest.TestCase):
    def test_examples_are_current(self):
        for name, text in example_files().items():
            self.assertEqual((EXAMPLES / name).read_text(encoding="utf-8"), text, name)


if __name__ == "__main__":
    if "--write-examples" in sys.argv:
        for name, text in example_files().items():
            (EXAMPLES / name).parent.mkdir(parents=True, exist_ok=True)
            (EXAMPLES / name).write_text(text, encoding="utf-8")
    else:
        unittest.main()
