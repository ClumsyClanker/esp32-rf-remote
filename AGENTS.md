# ESP32 RF remote

Notes for AI agents. ESPHome config for a 433 MHz transmitter and receiver that lets Home Assistant copy simple remotes: a fixed code, or a code with a press counter. Ceiling fans are the author's own example. All codes in the repo are made up. It is adapted from a working build. The send paths, Learning mode and the 3.3 V wiring of both radios have not been tried on hardware in this form.

The receiver stays in the finished device, so the user can learn more remotes later with the same steps.

## Rules

- Only for devices the user owns. Don't help with rolling-code devices (garage doors, gates, cars).
- It doesn't do infrared or Bluetooth. A similar infrared build is planned, with no date.
- The user's codes go in `my-buttons.yaml`. Never commit that file, `secrets.yaml` or anything in `captures/`, and don't paste their codes into issues or public chats.
- Before telling the user to plug in USB, tell them to unplug the USB-C breakout: both feed the same 5 V.
- The WL102-341 transmitter is rated 2.0 to 3.6 V: never 5 V. Keep the 10 kΩ resistor from `DAT` to GND, which should keep it silent while the ESP32 isn't driving the pin.
- Nothing confirms that a command arrived. Don't help use this for heaters or anything unsafe when a command gets lost.

## Files

- `rf-controller.yaml`: the whole device. `air-sensors.yaml` is optional.
- `my-buttons.example.yaml`: copy to `my-buttons.yaml`, which the main config includes.
- `tools/analyze_captures.py`: classifies recordings and prints YAML. Standard library only.
- `tools/test_analyze_captures.py`: its tests. `--write-examples` rebuilds `examples/`.
- `hardware/`: schematic and KiCad files.

## Pins (ESP32-C3 SuperMini)

| Pin | Use |
|---|---|
| GPIO3 | receiver data (receiver on 3.3 V, so no level converter) |
| GPIO4 | transmitter data, direct, with 10 kΩ to GND |
| GPIO5, GPIO6 | I2C SDA, SCL (optional sensors) |
| GPIO2, GPIO8, GPIO9 | strapping pins: leave them free |
| GPIO18, GPIO19 | USB: leave them free |

For another board, change `esp32: board:`, `rx_pin`, `tx_pin` and the I2C pins, and look up that chip's own strapping pins. The receiver and transmitter use the RMT peripheral; chips without it (ESP32-C2, C61) are untested here.

## Flow: capture, classify, send

1. **Capture.** Learning mode on (it turns itself off after 15 minutes), one file per button, 10 presses in a row a second apart, from `esphome logs`. The lines the tool reads are `press N protocol P code 0x...`, `Received RCSwitch Raw: ...` and `raw t=... n=... from=...:`. If you change those log formats in the YAML, change the patterns in the tool.
2. **Classify.** Run the tool. It counts separate presses, not repeated frames, and says which presses it ignored, or only how many if ESPHome didn't decode them.
3. **Send.** Pick by result:

| Result | Send with |
|---|---|
| Fixed, protocol 1 | script `send_frame` (bits as text, pulse length) |
| Fixed, other protocol | `remote_transmitter.transmit_rc_switch_raw` in a button (no Home Assistant action does this) |
| Fixed, not decoded or not really protocol 1 | action `send_raw`, from a Home Assistant script |
| Toggle | the two printed buttons; try one alone first, then both in turn |
| Counter remote | script `send_counter_button` |
| Looks like a counter | record 9 or more presses in a row; if the layout differs, see below |
| MIXED, NOISY, LOOKS FIXED, DIFFERS, NOT ENOUGH, No simple counter | record 10 presses again, closer to the receiver; no button until the presses agree |
| Many random bits | rolling code: stop and tell the user |

Test protocol 1 codes with the `send_code` action first, then add a button to `my-buttons.yaml`. `send_counter_button` uses the flashed `counter_check` and `counter_pulse_us`, so set those and flash before testing it. All counter buttons share that one pair, and both lines must stay in `my-buttons.yaml` even without a counter remote.

`send_frame` and `send_raw` refuse bursts over 1 second. Keep that limit: a second send blocks the main loop until the first is done, and the watchdog resets the chip after 5 seconds.

## Adapting the counter example

The layout is in the comment above `send_counter_button`. To fit another remote:

1. Record enough presses in a row of one button to see the counter wrap. Record a second button and, if there is one, a second remote.
2. Bits that differ only between buttons are the button. Bits that differ only between remotes are the ID. Bits that go up by one per press are the counter.
3. Bits that change but don't count are the check. Try XOR of all hex digits first, then their sum.
4. Change the layout in every place in `rf-controller.yaml` that uses it: `send_counter_button` builds the frame, the limits check above it assumes 32 bits, the first `on_raw` lambda reads 32 bits from a 66-entry frame, the second `on_rc_switch` lambda reads the counter from the real remote, and `remember_counter` stores it. `tools/analyze_captures.py` knows the layout too (the check digit in `xor_digits` and `Changes`, where the counter search starts, `fits_example`, `wraps` and the button it prints), and so do its tests.
5. Rebuild a recorded frame from its ID, button and counter, and compare it bit for bit before sending anything.

## Validate

```sh
python3 tools/test_analyze_captures.py
esphome config rf-controller.yaml    # ESPHome 2026.12.2 or newer; needs secrets.yaml and my-buttons.yaml
esphome compile rf-controller.yaml   # config does not check the C++ in lambdas
```

`esphome config` prints secrets when its output is not redacted, so don't share it. Then test on the real device: press each button 10 times and count how often it reacts.
