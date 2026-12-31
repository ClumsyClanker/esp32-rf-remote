# ESP32 RF remote

One small ESP32 board that lets Home Assistant copy simple 433 MHz remotes, using ESPHome. It listens to your remote, helps you work out its codes, then sends them itself. It is meant for remotes that send the same code on every press, which many do. It also has a worked example for one kind of remote that adds a press counter.

Ceiling fans are the author's own example: one board runs several of them from one spot. The receiver stays in the finished device, so you can learn more remotes later.

**What has been tested:** this is a cleaned-up version of that working fan build. The receiver wiring, the counter logic and the order of the signals come from it. These parts are new or changed, compile on ESPHome 2026.12.2, and have not been tried on hardware yet:

- every way of sending (`send_code`, `send_raw`, `send_counter_button` and ESPHome's own sender)
- Learning mode and the recording steps
- both radios on 3.3 V (the working build ran them on 5 V through a level converter, which is over the transmitter's rating)

Test it on your own device before you rely on it. It is a base to start from, not a finished product. Every code and ID here is made up, so you need to record your own remote. If you work with an AI agent, point it at [AGENTS.md](AGENTS.md).

**Watch the build:** [YouTube](https://www.youtube.com/shorts/OfivTmdlBBQ) · [Instagram](https://www.instagram.com/clumsyclanker/reel/Dhl9I2MA1TU/) · [TikTok](https://www.tiktok.com/@clumsyclanker)

**Before you start**

- Only use this on devices you own, and check your local rules for transmitting on 433 MHz.
- Keep your recorded codes private: anyone nearby who has them can run your devices.
- Nothing confirms that a command arrived. Don't use this for heaters, or for anything that is unsafe when a command gets lost.

## What it can't control

- Rolling-code devices such as garage doors, gates and car keys
- Infrared remotes. A similar infrared build is planned, with no date yet.
- Bluetooth remotes
- Remotes on another frequency (315 MHz, 868 MHz, 2.4 GHz). Look for "433.92 MHz" on the back of the remote or in its manual.
- 433 MHz remotes that use FSK. These modules only do simple on/off signals (ASK/OOK), which is what most cheap remotes use.

## Parts

- ESP32-C3 SuperMini
- RX470C 433 MHz receiver (a superheterodyne type; the very cheap green ones hear a lot less)
- 433 MHz ASK/OOK transmitter that runs on 3.3 V. Ours is a WL102-341, rated 2.0 to 3.6 V.
- 10 kΩ resistor (4.7k to 47k works)
- 2 spring antennas for 433 MHz, if the modules came without. A straight 17.3 cm (6.8 in) wire works too.
- A USB-C data cable and a 5 V USB supply
- Pin sockets for the modules, so you can take them out again
- Optional: USB-C breakout for power, plus two 5.1 kΩ resistors if it doesn't have them. The board's own USB port works too.
- Optional: BME280 and SGP41 air sensors

## Wiring

![Schematic](hardware/schematic.png)

The KiCad files are in [hardware/](hardware/).

| From | To |
|---|---|
| 5 V | ESP32 `5V`, nothing else |
| ESP32 `3V3` | transmitter `+` and `EN`, receiver `VCC`, air sensors |
| GND | everything |
| Receiver `DATA` (either one) | ESP32 `GPIO3` |
| ESP32 `GPIO4` | transmitter `DAT`, directly |
| 10 kΩ resistor | between transmitter `DAT` and GND |
| Antennas | `ANT` on each radio module |
| USB-C breakout `VBUS` (optional) | 5 V |
| USB-C breakout `CC1` and `CC2` (optional) | a 5.1 kΩ resistor each to GND (4.1k to 6.1k works). Skip them if the breakout already has two resistors marked `512`. |
| Air sensors `SDA` / `SCL` (optional) | ESP32 `GPIO5` / `GPIO6` |
| BME280 `CSB` (if your board has the pin) | `3V3` |
| BME280 `SDO` (if your board has the pin) | GND, for address 0x76 |

- **One power source at a time.** The breakout and the board's own USB port share the same 5 V. With both plugged in, one supply feeds back into the other, which can damage the board or your computer. Unplug one first.
- **Never give a WL102-341 5 V.** Its limit is 3.6 V. For another transmitter, look up its rating.
- **Keep the receiver on 3.3 V too.** On 5 V its data would also be 5 V, and the ESP32's pins take 3.3 V. If yours only works on 5 V, put a level converter between its `DATA` and `GPIO3`.
- Pin names differ between modules, so go by the print on yours. A 3-pin transmitter has no `EN`: leave that wire out. If yours has one, check in its datasheet that high means on.
- Unplug the power before you take a module out or put it in.

**Why the resistor on `DAT`:** the transmitter sends for as long as `DAT` is high. While the ESP32 restarts, is being flashed or has crashed, nothing drives that pin. If it floated high, the transmitter would send a steady signal and block 433 MHz nearby. The resistor should hold it low. We haven't measured this, so check yours: with a multimeter, `DAT` should read close to 0 V while you hold the board's `RST` button. Don't put a level converter in this line, because its pull-up resistors would hold `DAT` high.

## Case

Our case started as the [Scifi Container](https://www.printables.com/model/1035911-scifi-container) by Kmech Toys (CC BY-NC 4.0), cut in half, doubled, and held shut with magnets.

**Print it:** [DIY ESP32 RF box on Printables](https://www.printables.com/model/1991548-diy-esp32-rf-box-scifi-container-remix) (base and lid, CC BY-NC-SA 4.0). The files are not in this repo and the MIT license doesn't cover them.

## Flash it

You need the [ESPHome command line](https://esphome.io/guides/installing_esphome/), version 2026.12.2 or newer, and Python 3. The commands below are for Linux and macOS. On Windows, Git Bash should run them too, but we haven't tried it.

1. Download or clone this repo and open a terminal in its folder. Run every command from there.
2. Copy `secrets.example.yaml` to `secrets.yaml` and fill in all five values. Choose your own `ap_password` and `ota_password`. The WiFi must be a 2.4 GHz network.
3. Copy `my-buttons.example.yaml` to `my-buttons.yaml`. Your own buttons go there later.
4. If you have the air sensors, uncomment the `air:` line under `packages:` in `rf-controller.yaml`.
5. **Unplug the USB-C breakout** if you use one.
6. Plug the board's own USB port into your computer and run `esphome run rf-controller.yaml`. If the board isn't found, hold its `BOOT` button while you plug it in.
7. To run it from the breakout, unplug USB first. Later updates go over WiFi with the same command.
8. Home Assistant finds the device by itself. Add it with the `api_key` from your secrets. If it doesn't show up, add the ESPHome integration by hand with the device's IP address.

If the board can't reach your WiFi, it opens a hotspot called "RF Controller Setup", with your `ap_password`, where you can enter another network. Anyone who can join it can change the WiFi settings and load other firmware onto the board, without the `ota_password`. So give it a long password of its own. If you don't want the hotspot, delete `ap:` and `captive_portal:` from `rf-controller.yaml`.

## Record your remote

1. In Home Assistant, turn on **Learning mode** on the device page. It is off by default because the receiver also hears your neighbors' remotes. It turns itself off after 15 minutes, and after a restart.
2. Make one recording per button, each in its own file. The file name becomes the button's name. Press the button 10 times in a row, about a second apart, then stop with Ctrl+C:

   ```sh
   mkdir -p captures
   PYTHONUNBUFFERED=1 esphome logs rf-controller.yaml --device OTA | tee captures/light.txt
   ```

   `PYTHONUNBUFFERED=1` shows each press right away. `--device OTA` connects over WiFi without asking. If that fails, give the device's IP address instead.
3. Turn Learning mode off again.
4. Run the script:

   ```sh
   python3 tools/analyze_captures.py captures/*.txt
   ```

You can also paste the values of the "Last RF code" sensor from Home Assistant into a file in `captures/`, one per line. The log is better: only the log shows leading zeros, the pulse length, and whether the signal really is the type ESPHome says it is. Home Assistant keeps what these sensors showed in its history.

The script tells you what it found:

- **Fixed:** the same code on every press. This is the common kind. It prints a button, or a raw replay (an `action:`) if ESPHome can't decode the signal.
- **Toggle:** two codes that take turns. It prints two buttons.
- **Counter:** a few bits go up by one on each press. It prints a button if the remote uses the same layout as our example and the recording shows the counter going from 7 back to 0. Nine presses in a row always show that. For another layout, [AGENTS.md](AGENTS.md) explains how to adapt the example, which means changing code.
- **"The timings are not protocol 1":** ESPHome calls the signal protocol 1, its most common type, but the pulses don't fit. A normal button would send the wrong signal, so none is printed for any kind of remote. For a fixed code you get a raw replay instead. For the others, the script says what to do.
- **Looks like a counter, or no simple counter found:** record 9 or more presses in a row, without gaps, and run it again.
- **Mixed, noisy, looks fixed or differs:** the presses don't agree well enough. Record again, about a meter (3 ft) from the receiver.
- **Not enough:** fewer than 5 usable presses. Record 10.
- **Many bits change with no pattern:** probably a rolling code, which this can't send.

Try it on the made-up recordings first: `python3 tools/analyze_captures.py examples/counter-remote/*.txt`

## Add buttons

- **The script printed a button:** paste it under `button:` in `my-buttons.yaml`, in place of the examples. Keep the two lines under `substitutions:`, because the build needs them. For a counter remote, replace their values with the printed ones. Then run `esphome run rf-controller.yaml` again.
- **It printed an `action:` for a raw replay:** put that in a script in Home Assistant, which you can add to a dashboard. It needs no flashing.

All counter buttons share one `counter_check` and one `counter_pulse_us`. If a second counter remote needs other values, this project can only run one of the two as it is.

Git ignores `my-buttons.yaml`, so your codes stay with you.

## Use it from Home Assistant

The buttons show up on the device page and work in dashboards and automations. You can also send a protocol 1 code without flashing, which is handy for testing:

```yaml
action: esphome.rf_controller_send_code
data:
  code: "010110100101101001010001"
  pulse_us: 350
```

```yaml
action: esphome.rf_controller_send_counter_button
data:
  remote_id: 74565   # 0x12345
  btn: 11            # 0xB
```

The counter action uses the `counter_check` and `counter_pulse_us` you flashed, so set those first.

`esphome.rf_controller_send_raw` replays raw timings, for remotes the receiver hears but can't decode. One send can last at most 1 second. Anything that breaks the limits is refused with a warning in the log.

## Troubleshooting

**Nothing happens at all when you send.** Turn Learning mode on and send again: the board should hear itself, and new lines show up in the log (for a raw replay, sometimes only `raw t=...` lines). If nothing shows up, check the transmitter's 3.3 V, `EN` and `DAT`. If it does, the transmitter works, but that says nothing about range, because the receiver sits right next to it. Check the antenna's joint, move the board close to the device and press twice. If the device still doesn't react, record the remote again.

**The device reacts only now and then.** On our fans, replaying the recorded code worked about 1 time in 6. Two things fixed it, and both are built in here:

1. **The remote adds a press counter and a check digit to every frame.** (A frame is one full copy of the code; remotes send several per press.) A replay repeats an old counter, so our fan mostly ignored it. If the script prints a `send_counter_button` for your remote, use that.
2. **The sync pulse has to follow each frame.** The sync is the short pulse and long silence that mark where a frame ends. `send_frame` sends one sync first, then every frame followed by its own sync, with no extra pause between them.

**Still unreliable, or too little range.** Move the board closer or stand the antennas upright. A straight 17.3 cm (6.8 in) wire often reaches further than a small spring. Then change these, depending on what you send:

- **Protocol 1 button:** try `pulse_us` in steps of 25 between 250 and 400, or raise `frame_repeats` in `rf-controller.yaml`.
- **Counter button:** the same, but the pulse length is `counter_pulse_us` in `my-buttons.yaml`.
- **Button for another protocol:** raise `times:` in the button.
- **Raw replay:** raise `repeats:` in the action. This one needs no flashing.

One send still has to fit in 1 second: 32 bits at 400 µs allow at most 15 repeats.

**The first press of a counter remote's button does nothing after a restart.** The board forgets the counter when it restarts and starts at 0, which the device may have seen last. Press again, or use the real remote once so the board can catch up.

**Nothing in the log when you press.** Check that Learning mode is still on. Then check the receiver's 3.3 V, its `DATA` wire and the antenna, and hold the remote a meter (3 ft) away. Check that the remote really is 433 MHz.

**"Last RF raw" changes but "Last RF code" doesn't.** Either the remote uses a format ESPHome doesn't decode, or it sends its code only once per press. The sensor waits for a repeat so that noise doesn't fill your history. Record the log and run the script on that: if every press is the same, it prints something you can use.

**Random codes when nobody presses anything.** That is noise or a neighbor. Lower `tolerance` in `rf-controller.yaml` a little.

**The controller logs codes when it sends.** In Learning mode it hears its own transmitter. Don't send while you record.

## More from Clumsy Clanker

- [A 3D printed Master Sword that lights up](https://www.youtube.com/shorts/uT3IyWKW5Cw)
- [Its battery pack, which took three tries](https://www.youtube.com/shorts/R-8F0XaWvcc)
- [All the builds on YouTube](https://www.youtube.com/@ClumsyClanker)

## License

[MIT](LICENSE)
