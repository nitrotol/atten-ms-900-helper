# atten-ms-900-helper

Control the **Atten MS-900** soldering station from Linux through the USB socket on its
back panel (an FT232R inside). The vendor's own software runs on Windows only.

The protocol the utility speaks: [atten-ms-900-protocol](https://github.com/nitrotol/atten-ms-900-protocol).

## Installation

Only Python 3 with its standard library is needed.

1. Find the serial number of the station's FT232R and put it in `udev/70-atten-ms900.rules`:
   ```bash
   udevadm info -q property -n /dev/ttyUSB0 | grep ID_SERIAL_SHORT
   ```
2. Install the rule and the utility:
   ```bash
   sudo install -m644 udev/70-atten-ms900.rules /etc/udev/rules.d/
   sudo install -m755 atten /usr/local/bin/
   sudo udevadm control --reload && sudo udevadm trigger
   ```
3. Your user must be in the `uucp` group (Arch) or `dialout` (Debian/Ubuntu); set
   `GROUP=` in the rule to match.

Without the rule you can name the port directly: `ATTEN_DEV=/dev/ttyUSB0 atten status`.

## Usage

```
atten status [--json]       state of all channels
atten watch [SEC]           one line every SEC seconds (default 1); * marks a channel that is on

atten on CH [--yes]         turn a channel on (starts heating; asks for confirmation)
atten off CH                turn a channel off
atten temp CH VALUE         set temperature in the station's current unit: 150-500 °C / 302-932 °F
atten air VALUE             hot-air flow, 25-99
atten pen on|off            desoldering pen (vacuum pump)
atten sleep 1|2 MINUTES     sleep timer of channel 1 or 2, 0-120, 0 = never
atten lock CH on|off        lock the front-panel keys of a channel
atten beep on|off           key beep
atten units c|f             temperature unit

atten raw COMMAND [--yes]   send a raw protocol command and print the reply payload
```

`CH` is `1`, `2`, `3` or `all`; channel 3 is the hot-air gun.

```
$ atten status
°C, beep on
ch1  GT-Y130   off  set 320°C  actual  22°C
ch2  GT-X150   off  set 320°C  actual  28°C
ch3  hot air   off  set 220°C  actual  24°C  air 50
pen  off

$ atten watch
23:02:37 °C  ch1 319/320  ch2  28/320  ch3* 24/220  air 50
```

Notes:

- **Heating needs confirmation.** `atten on` asks before turning a channel on; without a
  terminal (in a script) it refuses unless `--yes` is given. `atten raw` refuses `C2x`
  (heating) and `C00` (factory reset) without `--yes`.
- Arguments are checked before anything is sent; values the station refuses are reported
  with its reason ("value out of range" and so on).
- `atten on` warns when the station did not turn the channel on, e.g. with no tool plugged in.
- Temperatures are shown and set in the unit the station is in; `atten units` switches it.
- The lock only affects the front panel: the station still accepts commands from the PC
  for a locked channel.
- The hot-air gun has no sleep timer: it sleeps while in its stand, and the station does
  not report that sleep.
- For a few seconds after power-on the station reports placeholder values; `status`
  marks them as not settled.
- There is no command to read the sleep timer or the calibration offset back, so `atten`
  does not offer calibration.

## Status

- Tested on one station, firmware version unknown: every command above was checked on it
  (`sleep` only with 0).
- The protocol and the meaning of every reply byte are described in
  [atten-ms-900-protocol](https://github.com/nitrotol/atten-ms-900-protocol).

## License

[MIT](LICENSE).
