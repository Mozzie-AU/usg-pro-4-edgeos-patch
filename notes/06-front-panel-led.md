# Front panel LED under EdgeOS

**Result: works without a kernel module.** Blue and white confirmed by eye on 20 Dec 2026. In the firmware from
tool 0.3.0 (`build/*-r3.tar`). r3 booted on the bench the same day and the LED went blue by itself.

## How the USG firmware does it
`unifigpio.ko` (USG only) drives two Octeon GPIO outputs, active high: **GPIO 14 = blue, GPIO 15 = white**.
`/proc/gpio/led_pattern` takes one digit per step (0 off, 1 blue, 2 white, 3 both). `led_tempo` is steps per
minute, default 120 (half a second each).

| USG state | Pattern | Tempo | Set by |
|---|---|---|---|
| Booting | 20 | 120 | `start.e221` |
| Ready, not adopted | 2 | 120 | `syswrapper.sh` `state_reload` |
| Adopted and running | 1 | 120 | same |
| Upgrading | 12 | 120 | same |
| Locate | 20 (not adopted) or 10 | 480 | same |
| Factory reset | 3 | 120 | `syswrapper.sh` |
| Stopped | 0 | 120 | `unifi-init stop` |

EdgeOS has `locate_led` and `last_led` in `ubnt_platform.ko`, but they override the LEDs on the port PHYs, not this one.

## EdgeOS
The EdgeOS kernel has the `octeon-gpio` driver and `/dev/gpiochip0`. Lines 14 and 15 have no other user.
`scripts/usgpro4_led.pl` (installed as `/usr/sbin/usgpro4-led`) drives them with Perl, which EdgeOS includes.

`usgpro4-led.service` follows the system state:

| EdgeOS state | LED | How it knows |
|---|---|---|
| Booting | White flashing | `/run/usgpro4-config-loaded` not there yet |
| Factory default config | White | `config.boot` matches `config.boot.default` (comments ignored) |
| Configured | Blue | any other config |
| Upgrading | Blue/white alternating | `/var/run/upgrading` (made by `ubnt-upgrade`) |
| Shutting down | Off | service stopped |

White that keeps flashing means the config never finished loading.

- `start-e.e220` starts the service. `post-config.e220` (a vendor hook) makes the "config loaded" file.
- By hand: `sudo usgpro4-led 1` (the service sets the LED only when the state changes).

## Tests
- State logic with mock files: correct for all six transitions.
- On the device under r2, piped over SSH: every pattern, the service's boot flash, and off when stopped.
- r3 bench boot: the LED flashes white during boot and turns blue once the config has loaded.
- Not tested yet: steady white on a default config, upgrade, and off at shutdown.
