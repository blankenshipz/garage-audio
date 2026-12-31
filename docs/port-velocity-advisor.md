# Port velocity advisor

A ported box moves a lot of air through a small hole. Up to a certain speed that is silent. Above it the air tears off at the edges of the port, and
every kick drum brings a puff: the port **chuffs**, and at still higher speed it stops working as a port. This advisor calculates how fast the air
gets, how long the port has to be, whether the port rings like an organ pipe near the crossover, and whether the box has the subsonic high-pass that
no ported box may be played without. The code is in `garage_audio/port_velocity_advisor.py` (standard library only) and is used as a
[command](#quickstart) or [from Python](#from-python).

It is read-only: it opens no file or device, does not use the network, plays nothing, writes nothing and applies nothing. Every report is
marked `"applied": false` and `"live_sound_changed": false`.

**It is a calculation from the values you type in, not a measurement.** Read the [model and physics limits](#model--physics-limits) too.

It judges:

- **Air velocity and chuffing**, against separate limits for straight and flared ports, with the smallest port that would be quiet.
- **Port length** for the tuning, from the Helmholtz formula with an end correction.
- **Pipe resonance**, the standing wave along the port, against the crossover.
- **Aspect ratio** of a slot, for the friction at its walls.
- **The subsonic high-pass**: without one, the report always fails.

It also prints a cut-only CamillaDSP snippet with the settings that are safe for the box as it is.

## When to use it

**Run it before you cut wood or pipe.** A port is cheap to change on paper and tedious to change once it is glued in. For a box that already
plays, run it as soon as you hear one of these:

| Your box | What you hear or plan | Do this now |
|---|---|---|
| A 12 inch shop subwoofer on a straight 4 inch PVC pipe | It puffs on kick drums | Run [`shop_12in_straight_4in_pipe`](#a-straight-4-inch-pipe-warn) with your own `--xmax-mm`, then [flare both ends](#the-same-pipe-with-flares-pass) |
| The same driver on a 3 inch pipe, because that was in the shop | It huffs, and the bass gets no louder | Run [`undersized_3in_pvc_12in`](#a-3-inch-pipe-fail). Turn down by the trim it states today, and build the [larger port](#a-larger-port-pass) next |
| A 15 inch garage subwoofer with two flared aero ports | Whether two ports are needed, and how long | Run `--preset garage_15in_dual_4in_aero`, and again with `--port-count 1`. See [one port or two](#one-port-or-two) |
| An 18 inch birch box with a slot along the floor | How flat the slot may be | Run `--preset birch_18in_slot_port` with your `--slot-width-cm` and `--slot-height-cm` before you cut the shelf. See [slots](#slots) |
| A small, low-tuned box with long, folded ports | A hollow note that stays when the bass stops | Run `--preset long_port_pipe_leak` with your `--crossover-hz`. See [pipe resonance](#pipe-resonance) |
| Any ported box without a subsonic high-pass | The cone flaps on low notes, or you do not know | **Stop and set the filter first.** Run `--preset missing_subsonic_15in --emit-yaml` with your own box. See [the subsonic high-pass](#the-subsonic-high-pass) |

Other pages look at the same system from another side:

- The [enclosure advisor](enclosure-advisor.md) designs the whole box from the Thiele-Small parameters and simulates cone and port at a given power.
  Use it to choose volume and tuning, and this page to judge the port. The two [use different conventions](#other-advisors-in-this-project).
- The [driver excursion advisor](driver-excursion-advisor.md) covers what the cone can take at a given level.
- The [group delay advisor](group-delay-advisor.md) covers how much port and subsonic high-pass delay the bass.
- [Subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md) is the general guide.

## Quickstart

Run every command from the root of the checkout. The outputs on this page are copied from real runs. A line `[...]` marks where one was shortened;
all others are complete. In the reports it stands for the assumptions, the CamillaDSP snippet and the safety note, which the first example shows in full.

### List the presets

```sh
python3 -m garage_audio.port_velocity_advisor --list-presets; echo "exit $?"
```

```text
Presets:
  shop_12in_flared_4in_aero      compact 12 inch shop subwoofer with one 4 inch aero port, flared at both ends
  garage_15in_dual_4in_aero      15 inch garage subwoofer with two flared 4 inch aero ports
  birch_18in_slot_port           18 inch subwoofer of birch plywood with a wide slot along the floor of the box
  shop_12in_straight_4in_pipe    12 inch shop subwoofer with a straight 4 inch pipe, close to chuffing
  garage_15in_thin_slot          15 inch garage subwoofer with a thin slot of 10:1
  low_tuned_10in_long_ports      low-tuned 10 inch subwoofer with two long, folded 4 inch ports
  undersized_3in_pvc_12in        12 inch subwoofer that blows through one straight 3 inch PVC pipe
  long_port_pipe_leak            small, very low-tuned box whose long ports ring at the high crossover of 120 Hz
  missing_subsonic_15in          good 15 inch ported box, but without any subsonic high-pass
exit 0
```

### A flared 4 inch port: PASS

A 12 inch driver in 60 liters, with one aero port that is flared at both ends:

```sh
python3 -m garage_audio.port_velocity_advisor --preset shop_12in_flared_4in_aero; echo "exit $?"
```

```text
Port velocity: PASS (shop_12in_flared_4in_aero)
  Box                60 l tuned to 30 Hz, crossover at 80 Hz, 20 C
  Driver             Sd 480 cm2, Xmax 12 mm, trim 0 dB
  Port               1 x circular 10.2 cm, flared_both, 81.7 cm2 in total
  Length             40.1 cm each, 45.2 cm effective (k 0.500)
  Air velocity       13.29 m/s, Mach 0.039; pass below 22, fail above 30 m/s
  Pipe resonance     380 Hz, 4.75 times the crossover
  Subsonic           24 Hz, at least 22.5 Hz needed
  Smallest area      49.4 cm2 for this drive, 51.8 cm2 recommended:
                     1 x 8.2 cm, or 1 x 15.8 x 3.3 cm
  Limits             limiter -1 dBFS, play cap 240 min
Checks:
  [PASS] PORT_VELOCITY_OK: The air in the port reaches 13.29 m/s (Mach 0.039) at 30 Hz, below 22 m/s.
  [PASS] PORT_LENGTH_OK: For 30 Hz in 60 l each port has to be 40.1 cm long (45.2 cm effective).
  [PASS] PIPE_RESONANCE_OK: The port resonates as a pipe at 380 Hz, 4.75 times the crossover at 80 Hz.
  [PASS] SUBSONIC_OK: The subsonic high-pass is at 24 Hz, at or above its floor of 22.5 Hz.
  [PASS] LIMITS_OK: The trim of 0 dB only cuts, and the limiter at -1 dBFS and the play cap of 240 min are within the safe bounds.
Assumptions:
  - U_peak takes the whole X_max at the tuning. A real cone moves least there, so this is a rule of thumb for sizing a port and no simulation of the driver in the box.
  - The box is a lossless Helmholtz resonator. Vb is the net volume, without the driver, the braces and the port itself; a long or wide port takes away a lot of it.
  - At a trim of 0 dB the loudest peak is taken to just reach X_max. The limiter is not counted as less velocity, as its ceiling says nothing about the excursion here.
  - The end corrections and the velocity limits are conventions. A sharp edge, a bend, a grille or a wall close to the port makes noise earlier.
CamillaDSP snippet for this box as it is (cut-only, not applied):
  filters:
    port_subsonic:
      type: BiquadCombo
      parameters:
        type: ButterworthHighpass
        freq: 24.0
        order: 4
    port_limiter:
      type: Limiter
      parameters:
        clip_limit: -1.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0]  # the outputs that play this subwoofer
      names: [port_subsonic, port_limiter]
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Never play a ported box without its subsonic high-pass, and check any snippet before you load it.
exit 0
```

### A straight 4 inch pipe: WARN

The same box with a plain piece of pipe and a driver with 2 mm more excursion:

```sh
python3 -m garage_audio.port_velocity_advisor --preset shop_12in_straight_4in_pipe; echo "exit $?"
```

```text
Port velocity: WARN (shop_12in_straight_4in_pipe)
  Box                60 l tuned to 30 Hz, crossover at 80 Hz, 20 C
  Driver             Sd 480 cm2, Xmax 14 mm, trim 0 dB
  Port               1 x circular 10.2 cm, unflared, 81.7 cm2 in total
  Length             37.7 cm each, 45.2 cm effective (k 0.732)
  Air velocity       15.50 m/s, Mach 0.045; pass below 14, fail above 17 m/s
  Pipe resonance     380 Hz, 4.75 times the crossover
  Subsonic           24 Hz, at least 22.5 Hz needed
  Smallest area      90.5 cm2 for this drive, 95.0 cm2 recommended:
                     1 x 11.0 cm, or 1 x 21.6 x 4.4 cm
  Limits             limiter -1 dBFS, play cap 240 min
Checks:
  [WARN] PORT_NEAR_CHUFFING: The air in the port reaches 15.50 m/s (Mach 0.045) at 30 Hz, from 14 to 17 m/s: it can chuff on loud, low notes.
  [PASS] PORT_LENGTH_OK: For 30 Hz in 60 l each port has to be 37.7 cm long (45.2 cm effective).
  [PASS] PIPE_RESONANCE_OK: The port resonates as a pipe at 380 Hz, 4.75 times the crossover at 80 Hz.
  [PASS] SUBSONIC_OK: The subsonic high-pass is at 24 Hz, at or above its floor of 22.5 Hz.
  [PASS] LIMITS_OK: The trim of 0 dB only cuts, and the limiter at -1 dBFS and the play cap of 240 min are within the safe bounds.
Recommendations:
  - Use at least 95 cm2 of port, for example 1 of 11.0 cm diameter, each 44.5 cm long.
  - Flares at both ends would also do, as they are quiet up to 22 m/s.
  - If the port has to stay, set the trim to -0.9 dB (now 0 dB).
[...]
exit 0
```

A warning still ends with exit status 0. The box works, but it can puff on loud, low notes.

### The same pipe with flares: PASS

Every option replaces one value of the preset. The air is just as fast as before, but a rounded end stays quiet for longer:

```sh
python3 -m garage_audio.port_velocity_advisor --preset shop_12in_straight_4in_pipe --flaring flared_both; echo "exit $?"
```

```text
Port velocity: PASS (shop_12in_straight_4in_pipe)
  Box                60 l tuned to 30 Hz, crossover at 80 Hz, 20 C
  Driver             Sd 480 cm2, Xmax 14 mm, trim 0 dB
  Port               1 x circular 10.2 cm, flared_both, 81.7 cm2 in total
  Length             40.1 cm each, 45.2 cm effective (k 0.500)
  Air velocity       15.50 m/s, Mach 0.045; pass below 22, fail above 30 m/s
  Pipe resonance     380 Hz, 4.75 times the crossover
  Subsonic           24 Hz, at least 22.5 Hz needed
  Smallest area      57.6 cm2 for this drive, 60.5 cm2 recommended:
                     1 x 8.8 cm, or 1 x 17.3 x 3.5 cm
  Limits             limiter -1 dBFS, play cap 240 min
Checks:
  [PASS] PORT_VELOCITY_OK: The air in the port reaches 15.50 m/s (Mach 0.045) at 30 Hz, below 22 m/s.
  [PASS] PORT_LENGTH_OK: For 30 Hz in 60 l each port has to be 40.1 cm long (45.2 cm effective).
  [PASS] PIPE_RESONANCE_OK: The port resonates as a pipe at 380 Hz, 4.75 times the crossover at 80 Hz.
  [PASS] SUBSONIC_OK: The subsonic high-pass is at 24 Hz, at or above its floor of 22.5 Hz.
  [PASS] LIMITS_OK: The trim of 0 dB only cuts, and the limiter at -1 dBFS and the play cap of 240 min are within the safe bounds.
[...]
exit 0
```

**If your straight pipe only warns, start here.** The flares also change the length, from 37.7 to 40.1 cm, so work out the new length before you cut or glue.

### A 3 inch pipe: FAIL

```sh
python3 -m garage_audio.port_velocity_advisor --preset undersized_3in_pvc_12in; echo "exit $?"
```

```text
Port velocity: FAIL (undersized_3in_pvc_12in)
  Box                50 l tuned to 32 Hz, crossover at 80 Hz, 20 C
  Driver             Sd 480 cm2, Xmax 12 mm, trim 0 dB
  Port               1 x circular 7.7 cm, unflared, 46.6 cm2 in total
  Length             21.5 cm each, 27.1 cm effective (k 0.732)
  Air velocity       24.87 m/s, Mach 0.072; pass below 14, fail above 17 m/s
  Pipe resonance     632 Hz, 7.90 times the crossover
  Subsonic           25 Hz, at least 24 Hz needed
  Smallest area      82.7 cm2 for this drive, 86.9 cm2 recommended:
                     1 x 10.6 cm, or 1 x 20.7 x 4.2 cm
  Limits             limiter -1 dBFS, play cap 240 min
Checks:
  [FAIL] PORT_CHUFFING: The air in the port reaches 24.87 m/s (Mach 0.072) at 32 Hz, above 17 m/s: it chuffs audibly and compresses the bass.
  [PASS] PORT_LENGTH_OK: For 32 Hz in 50 l each port has to be 21.5 cm long (27.1 cm effective).
  [PASS] PIPE_RESONANCE_OK: The port resonates as a pipe at 632 Hz, 7.90 times the crossover at 80 Hz.
  [PASS] SUBSONIC_OK: The subsonic high-pass is at 25 Hz, at or above its floor of 24 Hz.
  [PASS] LIMITS_OK: The trim of 0 dB only cuts, and the limiter at -1 dBFS and the play cap of 240 min are within the safe bounds.
Recommendations:
  - Use at least 87 cm2 of port, for example 1 of 10.6 cm diameter, each 43.7 cm long.
  - If the port has to stay, set the trim to -5.0 dB (now 0 dB).
[...]
exit 1
```

### A larger port: PASS

Flares alone do not save the 3 inch pipe: 24.87 m/s is still a `WARN` with them. A flared 4 inch port does it:

```sh
python3 -m garage_audio.port_velocity_advisor --preset undersized_3in_pvc_12in --diameter-cm 10.2 --flaring flared_both; echo "exit $?"
```

```text
Port velocity: PASS (undersized_3in_pvc_12in)
  Box                50 l tuned to 32 Hz, crossover at 80 Hz, 20 C
  Driver             Sd 480 cm2, Xmax 12 mm, trim 0 dB
  Port               1 x circular 10.2 cm, flared_both, 81.7 cm2 in total
  Length             42.5 cm each, 47.6 cm effective (k 0.500)
  Air velocity       14.17 m/s, Mach 0.041; pass below 22, fail above 30 m/s
  Pipe resonance     360 Hz, 4.50 times the crossover
  Subsonic           25 Hz, at least 24 Hz needed
  Smallest area      52.6 cm2 for this drive, 55.3 cm2 recommended:
                     1 x 8.4 cm, or 1 x 16.3 x 3.4 cm
  Limits             limiter -1 dBFS, play cap 240 min
Checks:
  [PASS] PORT_VELOCITY_OK: The air in the port reaches 14.17 m/s (Mach 0.041) at 32 Hz, below 22 m/s.
  [PASS] PORT_LENGTH_OK: For 32 Hz in 50 l each port has to be 42.5 cm long (47.6 cm effective).
  [PASS] PIPE_RESONANCE_OK: The port resonates as a pipe at 360 Hz, 4.50 times the crossover at 80 Hz.
  [PASS] SUBSONIC_OK: The subsonic high-pass is at 25 Hz, at or above its floor of 24 Hz.
  [PASS] LIMITS_OK: The trim of 0 dB only cuts, and the limiter at -1 dBFS and the play cap of 240 min are within the safe bounds.
[...]
exit 0
```

The new port is 42.5 cm long instead of 21.5 cm. **A larger port always has to be longer** for the same tuning, so check that it fits the box.

### The snippet for a failing box

Until the new port is built, the old one can be played more quietly. `--emit-yaml` prints only the snippet with the settings for that:

```sh
python3 -m garage_audio.port_velocity_advisor --preset undersized_3in_pvc_12in --emit-yaml; echo "exit $?"
```

```text
filters:
  port_trim:
    type: Gain
    parameters:
      gain: -5.0
      scale: dB
  port_subsonic:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 25.0
      order: 4
  port_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0]  # the outputs that play this subwoofer
    names: [port_trim, port_subsonic, port_limiter]
exit 1
```

**The exit status is still 1**, because it judges the box as you described it and not the snippet. A script must not take the printed YAML for a pass.
With `--trim-db -5` the same box passes. The trim costs 5 dB of level; the larger port costs none.

### All presets

`--all` prints every report and then a summary, with velocity, length of each port and pipe resonance. Only its last ten lines are requested here, and
the exit status is that of the advisor and not of `tail` (`PIPESTATUS` needs bash):

```sh
python3 -m garage_audio.port_velocity_advisor --all | tail -n 10; echo "exit ${PIPESTATUS[0]}"
```

```text
Summary:
  PASS  shop_12in_flared_4in_aero       13.29 m/s    40.1 cm    380 Hz
  PASS  garage_15in_dual_4in_aero        8.72 m/s    45.0 cm    337 Hz
  PASS  birch_18in_slot_port             6.84 m/s    16.0 cm    259 Hz
  WARN  shop_12in_straight_4in_pipe     15.50 m/s    37.7 cm    380 Hz
  WARN  garage_15in_thin_slot            5.70 m/s    39.6 cm    216 Hz
  WARN  low_tuned_10in_long_ports        4.44 m/s   106.4 cm    154 Hz
  FAIL  undersized_3in_pvc_12in         24.87 m/s    21.5 cm    632 Hz
  FAIL  long_port_pipe_leak              4.26 m/s   136.0 cm    122 Hz
  FAIL  missing_subsonic_15in            8.72 m/s    46.7 cm    331 Hz
exit 1
```

It is 1 as soon as one preset fails, and three of them are meant to.

### Your own box

Without a preset, state the port, the box and the driver. This is an 8 inch driver in 30 liters:

```sh
python3 -m garage_audio.port_velocity_advisor --port-type circular --diameter-cm 7.7 --flaring flared_both --vb-liters 30 --fb-hz 38 --sd-cm2 220 --xmax-mm 8 --subsonic-hz 30; echo "exit $?"
```

```text
Port velocity: PASS
  Box                30 l tuned to 38 Hz, crossover at 80 Hz, 20 C
  Driver             Sd 220 cm2, Xmax 8 mm, trim 0 dB
  Port               1 x circular 7.7 cm, flared_both, 46.6 cm2 in total
  Length             28.2 cm each, 32.1 cm effective (k 0.500)
  Air velocity       9.02 m/s, Mach 0.026; pass below 22, fail above 30 m/s
  Pipe resonance     535 Hz, 6.69 times the crossover
  Subsonic           30 Hz, at least 28.5 Hz needed
  Smallest area      19.1 cm2 for this drive, 20.1 cm2 recommended:
                     1 x 5.1 cm, or 1 x 9.6 x 2.1 cm
  Limits             limiter -1 dBFS, play cap 240 min
Checks:
  [PASS] PORT_VELOCITY_OK: The air in the port reaches 9.02 m/s (Mach 0.026) at 38 Hz, below 22 m/s.
  [PASS] PORT_LENGTH_OK: For 38 Hz in 30 l each port has to be 28.2 cm long (32.1 cm effective).
  [PASS] PIPE_RESONANCE_OK: The port resonates as a pipe at 535 Hz, 6.69 times the crossover at 80 Hz.
  [PASS] SUBSONIC_OK: The subsonic high-pass is at 30 Hz, at or above its floor of 28.5 Hz.
  [PASS] LIMITS_OK: The trim of 0 dB only cuts, and the limiter at -1 dBFS and the play cap of 240 min are within the safe bounds.
[...]
exit 0
```

`--xmax-mm` is the **one-way** excursion. Some data sheets state it peak to peak; enter half of that. If you leave out `--subsonic-hz`, there is no
high-pass, and the report fails.

### JSON

An excerpt of `--json`; the shortened places are marked:

```sh
python3 -m garage_audio.port_velocity_advisor --preset undersized_3in_pvc_12in --json
```

```text
{
  "schema_version": 1,
  "kind": "port_velocity_audit",
  "applied": false,
  "live_sound_changed": false,
  "ok": false,
  "status": "FAIL",
  "preset": "undersized_3in_pvc_12in",
[...]
  "air": {
    "displaced_volume_cm3": 576.0,
    "u_peak_m3s": 0.115812,
    "v_port_mps": 24.870299,
    "mach": 0.072463,
    "pass_below_mps": 14.0,
    "fail_above_mps": 17.0
  },
  "pipe": {
    "f_pipe_hz": 632.357374,
    "crossover_hz": 80.0,
    "ratio": 7.904467,
    "max_crossover_hz": 252.9
  },
[...]
  "safe_port": {
    "min_area_cm2": 82.722623,
    "recommended_area_cm2": 86.858754,
    "single_diameter_cm": 10.6,
    "diameter_per_port_cm": 10.6,
    "slot_width_cm": 20.7,
    "slot_height_cm": 4.2,
    "length_cm": 43.669255,
    "f_pipe_hz": 333.681637
  },
[...]
  "findings": [
    {
      "code": "PORT_CHUFFING",
      "category": "chuffing",
      "severity": "FAIL",
      "message": "The air in the port reaches 24.87 m/s (Mach 0.072) at 32 Hz, above 17 m/s: it chuffs audibly and compresses the bass.",
      "recommendations": [
        "Use at least 87 cm2 of port, for example 1 of 10.6 cm diameter, each 43.7 cm long.",
        "If the port has to stay, set the trim to -5.0 dB (now 0 dB)."
      ]
    },
[...]
}
```

### A refused value

```sh
python3 -m garage_audio.port_velocity_advisor --preset undersized_3in_pvc_12in --trim-db 3; echo "exit $?"
```

```text
error: trim_db: must be a finite number from -60 to 0 dB
exit 2
```

There is one `error:` line on stderr and no report. With `--json`, a refused value is also printed as an object with `code` and `message` on stdout. A
wrong option is not: it only prints the line on stderr.

### In a pipe

A reader that leaves early, like `head`, does not change the verdict. The exit status stays 0, 1 or 2 and never becomes 141. `head -n 0` leaves
without reading anything, so there the pipe is already closed when the advisor prints (bash again):

```sh
python3 -m garage_audio.port_velocity_advisor --preset shop_12in_flared_4in_aero | head -n 1; echo "exit ${PIPESTATUS[0]}"
python3 -m garage_audio.port_velocity_advisor --preset undersized_3in_pvc_12in | head -n 1; echo "exit ${PIPESTATUS[0]}"
python3 -m garage_audio.port_velocity_advisor --all | head -n 0; echo "exit ${PIPESTATUS[0]}"
python3 -m garage_audio.port_velocity_advisor --trim-db 3 --preset undersized_3in_pvc_12in 2>&1 | head -n 0; echo "exit ${PIPESTATUS[0]}"
```

```text
Port velocity: PASS (shop_12in_flared_4in_aero)
exit 0
Port velocity: FAIL (undersized_3in_pvc_12in)
exit 1
exit 1
exit 2
```

### From Python

```python
from garage_audio.port_velocity_advisor import audit_port_velocity

report = audit_port_velocity('shop_12in_straight_4in_pipe', xmax_mm=16, crossover_hz=90)
print(report.status, round(report.air.v_port_mps, 2), 'm/s')
print(round(report.safe_port.recommended_area_cm2, 1), 'cm2 of port recommended')
print(report.recommendations()[0])
```

```text
FAIL 17.72 m/s
108.6 cm2 of port recommended
Use at least 109 cm2 of port, for example 1 of 11.8 cm diameter, each 51.8 cm long.
```

An invalid value raises `PortVelocityAdvisorError`, a `ValueError` with `code` and `message`. The parts can be used on their own:

| Function | Result |
|---|---|
| `audit_port_velocity(preset=None, **values)` | The `PortVelocityReport`; `to_dict()` is the JSON report |
| `speed_of_sound(ambient_temp_c)` | The speed of sound in m/s |
| `circular_area_cm2(diameter_cm, port_count)`, `slot_area_cm2(slot_width_cm, slot_height_cm, port_count)` | The area of all ports together |
| `equivalent_diameter_cm(area_cm2)`, `slot_aspect_ratio(slot_width_cm, slot_height_cm)` | The shape of one port |
| `end_correction_factor(flaring)` | The factor `k` |
| `effective_length_m(area_cm2, vb_liters, fb_hz, ambient_temp_c)`, `physical_length_m(l_eff_m, d_eq_cm, flaring)` | The two lengths |
| `peak_volume_velocity(sd_cm2, xmax_mm, fb_hz, trim_db)`, `port_velocity(u_peak_m3s, area_cm2)` | The air |
| `velocity_limits(flaring)`, `chuffing_verdict(v_port_mps, flaring)` | The limits and the judgement |
| `pipe_resonance_hz(l_eff_m, ambient_temp_c)`, `pipe_verdict(f_pipe_hz, crossover_hz)` | The standing wave |
| `aspect_verdict(aspect_ratio)`, `length_verdict(l_phys_m, vb_liters)` | Slot and length |
| `subsonic_floor_hz(fb_hz)`, `subsonic_verdict(subsonic_hz, fb_hz, subsonic_enabled)` | The high-pass |
| `minimum_area_cm2(u_peak_m3s, flaring)`, `recommend_trim(v_port_mps, flaring, trim_db)` | The smallest port, or the trim for the present one |
| `render_camilladsp_yaml(subsonic_hz, limiter_dbfs, trim_db)`, `assert_cut_only(trim_db, limiter_dbfs, camilladsp_yaml)` | The checked snippet, and the check |
| `list_presets()` | The values of all presets |

## Presets

| Preset | Box | Port | Velocity | Length each | Pipe resonance | Status | Not passed |
|---|---|---|---|---|---|---|---|
| `shop_12in_flared_4in_aero` | 60 l at 30 Hz | 1 × 10.2 cm, `flared_both` | 13.29 m/s | 40.1 cm | 380 Hz (4.75 ×) | `PASS` |  |
| `garage_15in_dual_4in_aero` | 120 l at 28 Hz | 2 × 10.2 cm, `flared_both` | 8.72 m/s | 45.0 cm | 337 Hz (4.21 ×) | `PASS` |  |
| `birch_18in_slot_port` | 200 l at 30 Hz | 1 × 50 × 8 cm slot, `slot_boundary` | 6.84 m/s | 16.0 cm | 259 Hz (3.24 ×) | `PASS` |  |
| `shop_12in_straight_4in_pipe` | 60 l at 30 Hz | 1 × 10.2 cm, `unflared` | 15.50 m/s | 37.7 cm | 380 Hz (4.75 ×) | `WARN` | `PORT_NEAR_CHUFFING` |
| `garage_15in_thin_slot` | 120 l at 28 Hz | 1 × 50 × 5 cm slot, `slot_boundary` | 5.70 m/s | 39.6 cm | 216 Hz (2.71 ×) | `WARN` | `SLOT_THIN` |
| `low_tuned_10in_long_ports` | 70 l at 25 Hz | 2 × 10.2 cm, `flared_both` | 4.44 m/s | 106.4 cm | 154 Hz (1.92 ×) | `WARN` | `PORT_TOO_LONG`, `PIPE_RESONANCE_NEAR` |
| `undersized_3in_pvc_12in` | 50 l at 32 Hz | 1 × 7.7 cm, `unflared` | 24.87 m/s | 21.5 cm | 632 Hz (7.90 ×) | `FAIL` | `PORT_CHUFFING` |
| `long_port_pipe_leak` | 60 l at 24 Hz | 2 × 10.2 cm, `flared_both` | 4.26 m/s | 136.0 cm | 122 Hz (1.01 ×) | `FAIL` | `PORT_TOO_LONG`, `PIPE_RESONANCE_LEAK` |
| `missing_subsonic_15in` | 120 l at 28 Hz | 2 × 10.2 cm, `flared_both` | 8.72 m/s | 46.7 cm | 331 Hz (4.14 ×) | `FAIL` | `SUBSONIC_MISSING` |

The velocity limits differ: a straight port or a slot that shares walls passes below 14 m/s, a flared one below 22 m/s. `missing_subsonic_15in` has a
perfectly good port and fails all the same.

The presets are examples and not data sheets. Replace their values with those of your own driver and box.

## Options

Without a preset, `--port-type`, `--vb-liters`, `--fb-hz`, `--sd-cm2`, `--xmax-mm` and the size of the port are required. The Python names are the same
with underscores; `--no-subsonic` is `subsonic_enabled=False` there.

| Option | Range | Meaning |
|---|---|---|
| `--port-type` | `circular`, `slot` | Shape of the port |
| `--flaring` | [see below](#port-length), default `unflared` | Ends of the port |
| `--diameter-cm` | 1 to 100 cm | Inner diameter of a circular port |
| `--slot-width-cm`, `--slot-height-cm` | 0.3 to 300 cm | Inner size of a slot |
| `--port-count` | 1 to 16, default 1 | Number of equal ports |
| `--vb-liters` | 1 to 5000 l | Net volume of the box |
| `--fb-hz` | 10 to 100 Hz | Tuning. Has to be below the crossover |
| `--sd-cm2` | 10 to 5000 cm² | Effective area of the cone |
| `--xmax-mm` | 0.1 to 100 mm | Linear excursion, one way |
| `--crossover-hz` | 30 to 250 Hz, default 80 | Crossover to the main speakers |
| `--subsonic-hz` | 0 to 250 Hz, or `none` | Corner of the subsonic high-pass. 0 and `none` mean that there is none, which fails |
| `--no-subsonic` | | The subsonic high-pass is disabled, which fails |
| `--limiter-dbfs` | -12.0 to -0.1 dBFS, default -1 | Limiter ceiling |
| `--trim-db` | -60 to 0 dB, default 0 | Trim of the subwoofer |
| `--ambient-temp-c` | -20 to 60 °C, default 20 | Temperature of the garage |
| `--play-cap-min` | Above 0, up to 240 min, default 240 | Play cap |
| `--preset` | [see above](#presets) | Start from these values |
| `--all` | | Judge every preset. Other options replace the values of each one |
| `--list-presets` | | Print the presets and exit |
| `--json` | | Print JSON |
| `--emit-yaml` | | Print only the CamillaDSP snippet of one audit |

`--preset`, `--all` and `--list-presets` exclude each other, and so do `--json` and `--emit-yaml`, and `--subsonic-hz` and `--no-subsonic`.

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`, with `--all` of any preset. Also with `--emit-yaml` |
| 2 | Invalid value or wrong arguments, with one `error:` line on stderr |

A closed pipe keeps the status of the verdict.

## How it is calculated

All formulas use SI units. `T` is the temperature of the garage in °C.

### Port length

```text
c        = 331.3 * sqrt(1 + T / 273.15)                 speed of sound
A_single = pi * (d / 2)^2    or    width * height       one port
A_port   = port_count * A_single                        all ports
d_eq     = sqrt(4 * A_single / pi)                      equivalent diameter of one port
L_eff    = c^2 * A_port / (4 * pi^2 * Fb^2 * Vb)        effective length
L_phys   = L_eff - k * d_eq                             length to cut, the same for every port
```

The air just outside of both ends moves too, so the port acts longer than it is. `k * d_eq` is the correction for both ends together:

| `--flaring` | `k` | Port |
|---|---|---|
| `unflared` (also `unflared_both`) | 0.732 | Straight pipe, one end flush with the panel and one free in the box |
| `flared_one` | 0.614 | One end flared |
| `flared_both` | 0.500 | Both ends flared |
| `slot_boundary` | 2.227 | A slot that shares three walls with the box. For slots only |

If `L_phys` is 0 or less, no port of this size reaches the tuning: `FAIL`. Below 2 cm it is hardly more than a hole, and above 1.5 times the edge of a
cube with the volume of the box it has to be folded: both `WARN`.

**Cut the port long and tune by shortening it.** Shortening is easy, and lengthening is not.

### Air velocity

```text
U_peak = 2 * pi * Fb * Sd * Xmax * 10^(trim / 20)       peak volume velocity
v      = U_peak / A_port                                peak air velocity
Mach   = v / c
A_min  = U_peak / v_pass                                v_pass = 14 or 22 m/s
```

| Port | `PASS` | `WARN` | `FAIL` |
|---|---|---|---|
| `unflared`, `slot_boundary` | Below 14 m/s | 14 to 17 m/s | Above 17 m/s |
| `flared_one`, `flared_both` | Below 22 m/s | 22 to 30 m/s | Above 30 m/s |

The recommended area is 5 % above `A_min`, so that it is below the limit and not on it. The recommended trim is rounded down to 0.1 dB.

For `undersized_3in_pvc_12in` by hand: `U_peak` = 2π × 32 Hz × 0.048 m² × 0.012 m = 0.1158 m³/s, through 0.004657 m² that is 24.87 m/s.

#### One port or two

Half the area means twice the velocity, but also a shorter port. `garage_15in_dual_4in_aero` with other ports:

| Ports | Velocity | Length each | Pipe resonance | Status | Not passed |
|---|---|---|---|---|---|
| 2 × 10.2 cm, flared | 8.72 m/s | 45.0 cm | 337 Hz | `PASS` |  |
| 1 × 10.2 cm, flared | 17.44 m/s | 19.9 cm | 674 Hz | `PASS` |  |
| 2 × 10.2 cm, straight | 8.72 m/s | 42.6 cm | 337 Hz | `PASS` |  |
| 1 × 10.2 cm, straight | 17.44 m/s | 17.6 cm | 674 Hz | `FAIL` | `PORT_CHUFFING` |

One flared port is enough here on paper, and it is much easier to fit. The second one buys headroom against chuffing, and costs length.

### Pipe resonance

```text
f_pipe = c / (2 * L_eff)
```

A tube that is open at both ends has a standing wave at this frequency, like an organ pipe. Whatever the crossover still lets through there comes out of
the port as a hollow tone. So `f_pipe` should be far above the crossover:

| `f_pipe` against the crossover | Status |
|---|---|
| Below 1.5 times | `FAIL` |
| From 1.5 to below 2.5 times | `WARN` |
| 2.5 times or more | `PASS` |

`long_port_pipe_leak` with other crossovers and with one port instead of two:

| Change | Velocity | Length each | Pipe resonance | Times the crossover | Status | Not passed |
|---|---|---|---|---|---|---|
| As it is, crossover at 120 Hz | 4.26 m/s | 136.0 cm | 122 Hz | 1.01 | `FAIL` | `PORT_TOO_LONG`, `PIPE_RESONANCE_LEAK` |
| `--crossover-hz 80` | 4.26 m/s | 136.0 cm | 122 Hz | 1.52 | `WARN` | `PORT_TOO_LONG`, `PIPE_RESONANCE_NEAR` |
| `--crossover-hz 80 --port-count 1` | 8.53 m/s | 65.4 cm | 243 Hz | 3.04 | `WARN` | `PORT_TOO_LONG` |

**Lower the crossover first, it costs nothing.** What helps for good is a shorter port. This box has far more port area than its small driver needs, and
with a single port the length halves too.

### Slots

The aspect ratio is the longer side over the shorter one. Above 8:1 it warns and above 16:1 it fails, as the friction at the walls takes away area.
`birch_18in_slot_port`, 50 cm wide, with other heights:

| Height | Aspect ratio | Velocity | Length | Status | Not passed |
|---|---|---|---|---|---|
| 8 cm | 6.2:1 | 6.84 m/s | 16.0 cm | `PASS` |  |
| 6 cm | 8.3:1 | 9.12 m/s | 6.2 cm | `WARN` | `SLOT_THIN` |
| 5 cm | 10.0:1 | 10.95 m/s | 1.7 cm | `WARN` | `PORT_TOO_SHORT`, `SLOT_THIN` |
| 3 cm | 16.7:1 | 18.25 m/s | -5.9 cm | `FAIL` | `PORT_CHUFFING`, `PORT_IMPOSSIBLE`, `SLOT_PINCHED` |

The end correction of a `slot_boundary` is large. That is why a flat slot in a large box can end up with a negative length: the tuning cannot be reached.

### The subsonic high-pass

Below the tuning the air in the port no longer holds the cone. It moves further and further while hardly any sound comes out, until something hits.
**So the high-pass is mandatory**, whatever the port looks like:

| Subsonic high-pass | Status |
|---|---|
| Missing, disabled, or below its floor of max(18 Hz, 0.75 × `Fb`) | `FAIL` |
| From the floor to 0.95 × `Fb` | `PASS` |
| Above 0.95 × `Fb` | `WARN`: it takes away the bass that the port is for |

The snippet always has one, as a Butterworth of 4th order (24 dB per octave). It keeps your corner if that passes, and otherwise takes the floor,
rounded up to 0.1 Hz. With `--subsonic-hz 21`, `missing_subsonic_15in` passes.

## Safety invariants

The advisor refuses what is outside of these limits, with exit status 2.

| Rule | Limit |
|---|---|
| **Cuts only** | The trim is 0 dB or less |
| **Limiter** | -12.0 to -0.1 dBFS |
| **4-hour play cap** | At most 240 min |

- **No ported box without a subsonic high-pass.** A missing or low one is a `FAIL`, and `render_camilladsp_yaml()` refuses to write a snippet without
  one or with one below 18 Hz.
- **The snippet is checked.** `assert_cut_only()` refuses a boost, a linear gain, an unknown filter type, and a snippet without limiter or subsonic
  high-pass. It is a strict scan of such snippets and no general YAML parser.
- **Nothing is applied.** The snippet is only printed. Set its `channels` to the outputs of this subwoofer, merge it into your own configuration with the
  limiter last, and check the result with the [DSP linter](dsp-linter.md).
- **Limiter and play cap are only checked as numbers.** The advisor sets no limiter and stops no music.

These are rules of the whole project: see [safety invariants](guides/safety-invariants.md).

## Model & Physics Limits

**The velocity is a rule of thumb for sizing and not a simulation.** `U_peak` takes the full `Xmax` at the tuning. A real cone moves *least* there, as
the port does the work, so this state does not occur as such. The number is a consistent yardstick to compare ports with, but the real velocity
depends on driver, power and music and can be lower or higher. For a calculation at a given power, use the [enclosure advisor](enclosure-advisor.md).

**Only the tuning is looked at.** Notes below it push more air through the port for the same sound. The subsonic high-pass limits that, but it is not
part of the velocity.

**The box is a lossless Helmholtz resonator.** Leaks, damping material and the losses in the port are missing. `Vb` is the **net** volume, without driver,
braces and the port itself. A long or wide port takes away a lot of it, so subtract it and calculate again.

**End corrections are conventions.** Those for flares and for slots along a wall vary the most between sources. A few centimeters of difference are
normal: cut long, measure the tuning, and shorten.

**The velocity limits are conventions as well.** Nothing changes suddenly at 14 or 22 m/s, and loud music hides noise that a sine tone shows. Treat
values just beside a limit as the same result. `flared_one` gets the limits of a flared port although its other end is sharp: read it with care.

**What makes a port noisier than calculated:** sharp or rough edges, tight bends, a grille over the opening, and a wall or a panel close to either end. A
nearby wall also lowers the tuning. None of this is modeled.

**The pipe resonance is an estimate.** Bends, the place of the port in the box and the resonances of the box itself shift it or make it louder. The slope
of the crossover is not taken into account.

**The limiter is not counted as less velocity.** Its ceiling says nothing about the excursion without knowing amplifier and driver. Only the trim lowers
the calculated velocity, and it is taken as if the box just reached `Xmax` without it. The [limiter advisor](limiter-advisor.md) calculates a real ceiling.

**Nothing is measured.** An impedance sweep shows the real tuning, and a slow sine sweep at moderate level, not below the tuning, lets you hear the chuffing.

**Read-only, always.** The advisor has no option to apply, load or play anything. All it does is print.

### Other advisors in this project

Three advisors calculate the air in a port, each for its own purpose. They do not agree in every number, and that is no error:

| | This advisor | [Enclosure advisor](enclosure-advisor.md#port-air-velocity) | [Driver excursion advisor](driver-excursion-advisor.md#port-noise) |
|---|---|---|---|
| Cone | Full `Xmax` at the tuning | Simulated at the stated power | Excursion at the target level |
| Straight port | `WARN` from 14, `FAIL` above 17 m/s | Warns above 17, fails above 25 m/s | Warns from 17 m/s or Mach 0.05, fails from 34 m/s or Mach 0.10 |
| Flared port | `WARN` from 22, `FAIL` above 30 m/s | The same limits | Flares are not modeled |
| End correction, straight | 0.732 × diameter | 0.732 × diameter | No length |
| End correction, flared | 0.500 × diameter for both ends | 0.85 × diameter | No length |

**So the lengths for flared ports differ.** The enclosure advisor counts more end correction and recommends a shorter port. For a tube of 10.2 cm this
alone makes (0.85 - 0.500) × 10.2 cm = 3.6 cm. If you use both, start with the longer one from here and shorten it until the tuning is right. The enclosure advisor
also has no correction for a slot along the walls of the box, and it calculates with a fixed speed of sound of 343 m/s.
