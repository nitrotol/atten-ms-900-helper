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
atten status           set and actual temperatures of the channels (read-only)
atten watch [SEC]      the same, repeatedly; Ctrl-C to quit
atten raw COMMAND      send an arbitrary command (e.g. C11) and print the raw reply
```

Example:

```
$ atten status
actual/set; ch1: 144/320°C  ch2:  63/320°C  ch3:  24/220°C  air 50  [flags 00 41 00 00 00 00]
```

> ⚠️ `atten raw` sends the command as is. `C2x` turns channels on (heating), `C5x` changes
> the set temperature, `C00` resets the station to factory settings.

## Status

- Tested on one station, firmware version unknown.
- Channel 3 is the hot-air gun. The `C10` reply lists channels from 3 down to 1.
- The flag bytes are shown as is for now; their meaning is documented in the
  [protocol description](https://github.com/nitrotol/atten-ms-900-protocol#c10-19-data-bytes).

## License

[MIT](LICENSE).
