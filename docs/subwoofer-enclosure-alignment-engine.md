# Subwoofer enclosure alignment engine

Sealed or ported, how large, how long is the port, and what keeps the cone alive? This engine answers these questions from the data sheet of the
driver, **before you cut wood**. It calculates the alignment, port noise, cone excursion and the highest level, and writes the protection as a
[CamillaDSP configuration](#camilladsp-configuration). The code is in `garage_audio/subwoofer_enclosure_alignment_engine.py` (standard library only).

It opens no audio device, does not use the network, plays nothing and applies nothing. **It is a calculation from the values you type in, not a measurement.**
Read the [limits of the model](#limits-of-the-model) too.

- The [enclosure advisor](enclosure-advisor.md) designs a box for a driver, and the [port velocity advisor](port-velocity-advisor.md) looks at flares and slots.
- The [excursion protection engine](subwoofer-excursion-protection-engine.md) also covers passive radiators and the mechanical limit Xmech.
- The [group delay advisor](group-delay-advisor.md) tells how much delay is audible.

## Quickstart

Run every command from the root of the checkout. Nothing has to be installed.

```sh
python3 -m garage_audio.subwoofer_enclosure_alignment_engine presets; echo "exit $?"
```

```text
Presets:
  sealed_12in_compact_qtc071           12 inch driver in a sealed box of 61.3 L with a flat Butterworth alignment
  ported_12in_garage_28hz_tuning       12 inch driver in a ported box of 85 L, tuned to 28 Hz
  ported_15in_high_output_24hz         15 inch driver in a ported box of 190 L with two ports, tuned to 24 Hz
  sealed_10in_under_bench_high_qtc     10 inch driver in a small sealed box of 16 L under a bench, with its peak cut
  unsafe_ported_no_subsonic            the ported 12 inch box without a subsonic high-pass. It is refused
  unsafe_ported_subsonic_below_floor   the ported 12 inch box with the high-pass at 15 Hz, below the floor. It is refused
exit 0
```

| Command | What it prints |
|---|---|
| `analyze` | Alignment, port, excursion and all [checks](#checks) |
| `sweep` | The same with a table from 15 to 120 Hz; `--points-per-octave` is 1, 2, 3, 6, 12 or 24 |
| `emit-yaml` | The protection as a CamillaDSP configuration, unless a check fails |
| `presets` | The presets |

The first three take `--preset NAME` or `--input FILE` (`-` is the standard input), and `analyze` and `sweep` also `--all`. Every command has `--json`.
`--all` includes the two unsafe presets on purpose, so it ends with exit status 2.

| Exit status | Meaning |
|---|---|
| 0 | Pass or warn |
| 1 | The input is valid, but a check fails: too much for the driver or the port, or a port that cannot be built |
| 2 | Refused: an unsafe setting, an invalid value or wrong arguments. With `--json` the reason is JSON on the standard output |

## Which box fits the driver

The **efficiency bandwidth product** EBP = Fs / Qes is the first hint:

| EBP | Hint |
|---|---|
| below 50 Hz | Sealed. The motor is weak for its suspension, and a port would boom |
| 50 to 90 Hz | Either |
| above 90 Hz | Ported. In a sealed box the bass would fall off early |

Without Qes the hint is `unknown`. It is a rule of thumb and never more than a warning.

| | Sealed | Ported |
|---|---|---|
| Slope below the box | 12 dB per octave | 24 dB per octave |
| Low bass from the same driver | Less | More, down to the tuning Fb |
| Group delay | Low | Higher, with a peak near Fb |
| Below the box frequency | The air holds the cone | **The cone is unloaded** |
| Errors in building | Forgiving | The volume and the port must be right |

### Sealed

With alpha = Vas / Vb, the box raises Q and resonance by the same factor: **Qtc = Qts sqrt(1 + alpha)** and **Fc = Fs sqrt(1 + alpha)**. A Qtc of 0.707 is the
Butterworth alignment, which is flat with the lowest F3 that is possible without a peak, and there F3 = Fc. A smaller box has a higher Qtc and a peak.

```sh
python3 -m garage_audio.subwoofer_enclosure_alignment_engine analyze --preset sealed_12in_compact_qtc071; echo "exit $?"
```

```text
Subwoofer enclosure alignment: PASS (sealed_12in_compact_qtc071)
  Driver           Fs 24 Hz, Qts 0.45, Vas 90 L, Xmax 14 mm, 300 W
  EBP              49.0 Hz, recommended box: sealed
  Box              sealed, 61.3 L, alpha 1.468
  Alignment        Qtc 0.707, Fc 37.7 Hz, F3 37.7 Hz, peak 0.0 dB
  Group delay      at most 7.2 ms at 24.3 Hz (box alone)
  Cone             10.2 mm at 5.0 Hz
  Protection       high-pass none, limiter -1.5 dBFS, 100 W at 0 dBFS
Checks:
  [PASS] enclosure_type: The EBP of 49.0 Hz suggests: sealed. The box is sealed.
  [PASS] sealed_qtc: Qtc is 0.707, with a peak of 0.0 dB.
  [PASS] cone_excursion: The cone moves 10.2 mm one-way at 5.0 Hz, 73 % of Xmax (14 mm).
  [PASS] rated_power: The driver gets up to 86 W and is rated for 300 W.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Start with the volume down.
exit 0
```

No high-pass is needed: even at 5 Hz the cone stays within Xmax at this power. The engine checks that, so with more power it warns or fails.

A 16 L box under a bench has a Qtc of 0.94. Its peak of 0.9 dB is small, and the preset cuts it with the EQ:

```sh
python3 -m garage_audio.subwoofer_enclosure_alignment_engine analyze --preset sealed_10in_under_bench_high_qtc; echo "exit $?"
```

```text
Subwoofer enclosure alignment: PASS (sealed_10in_under_bench_high_qtc)
  Driver           Fs 30 Hz, Qts 0.5, Vas 40 L, Xmax 12 mm, 200 W
  EBP              48.4 Hz, recommended box: sealed
  Box              sealed, 16 L, alpha 2.500
  Alignment        Qtc 0.935, Fc 56.1 Hz, F3 45.6 Hz, peak 0.9 dB
  Group delay      at most 5.8 ms at 46.5 Hz (box alone)
  Cone             7.3 mm at 33.6 Hz
  Protection       high-pass none, limiter -1.5 dBFS, 150 W at 0 dBFS
Checks:
  [PASS] enclosure_type: The EBP of 48.4 Hz suggests: sealed. The box is sealed.
  [PASS] sealed_qtc: Qtc is 0.935, with a peak of 0.9 dB.
  [PASS] cone_excursion: The cone moves 7.3 mm one-way at 33.6 Hz, 61 % of Xmax (12 mm).
  [PASS] rated_power: The driver gets up to 128 W and is rated for 200 W.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Start with the volume down.
exit 0
```

### Ported

The response is that of the 4th-order network of Small with the leakage loss QL (7 if you do not state it):

```text
H(s) = s^4 / (s^4 + a3 s^3 + a2 s^2 + a1 s + 1),   s = j f / F0,   F0 = sqrt(Fs Fb),   h = Fb / Fs
```

Some texts write s = j f / Fs. The last term is then h^2 and not 1, so that both agree only for a box that is tuned to Fs.

```sh
python3 -m garage_audio.subwoofer_enclosure_alignment_engine sweep --preset ported_12in_garage_28hz_tuning; echo "exit $?"
```

```text
Subwoofer enclosure alignment: PASS (ported_12in_garage_28hz_tuning)
  Driver           Fs 28 Hz, Qts 0.36, Vas 100 L, Xmax 14 mm, 400 W
  EBP              71.8 Hz, recommended box: either
  Box              ported, 85 L, Fb 28 Hz, alpha 1.176, h 1.000, QL 7
  Alignment        F3 29.8 Hz
  Port             1 x 14.0 cm, 58.6 cm long, pipe resonance 249 Hz
  Port air         14.5 m/s (Mach 0.042) at 26.5 Hz
  Group delay      at most 22.1 ms at 25.4 Hz (box alone)
  Cone             10.1 mm at 21.0 Hz; without high-pass 39.2 mm at 5.0 Hz
  Protection       high-pass 23 Hz, limiter -2 dBFS, 250 W at 0 dBFS
Checks:
  [PASS] enclosure_type: The EBP of 71.8 Hz suggests: either. The box is ported.
  [PASS] cone_excursion: The cone moves 10.1 mm one-way at 21.0 Hz, 72 % of Xmax (14 mm).
  [PASS] rated_power: The driver gets up to 199 W and is rated for 400 W.
  [PASS] subsonic_highpass: The high-pass at 23 Hz meets the floor of 19.6 Hz. Without it the cone would move 39.2 mm at 5.0 Hz, below the tuning of 28 Hz.
  [PASS] port_velocity: The air in the port reaches 14.5 m/s (Mach 0.042) at 26.5 Hz; it can chuff from 17 m/s.
  [PASS] port_length: Each port is 58.6 cm long.
  [PASS] pipe_resonance: The port resonates like an organ pipe at 249 Hz; 3 times the crossover is 240 Hz.
      Hz  box dB  delay ms  cone mm  no HPF mm  max SPL  limited by   port m/s
    15.0   -22.6      16.4     5.29      26.49     84.4  xmax              2.2
    18.9   -14.9      18.4     9.21      19.80     94.6  xmax              6.3
    23.8    -7.7      21.7     8.35       9.87    107.9  rated_power      13.1
    28.0    -3.9      21.1     3.62       3.75    111.7  rated_power      14.2
    30.0    -2.9      19.2     4.68       4.77    112.7  rated_power      13.2
    37.8    -1.4      10.8     8.88       8.91    114.2  rated_power       7.9
    47.6    -1.1       5.9     8.33       8.33    114.5  rated_power       4.2
    60.0    -0.8       3.5     6.42       6.42    114.8  rated_power       2.1
    75.6    -0.6       2.2     4.56       4.56    115.0  rated_power       1.1
    95.2    -0.4       1.4     3.11       3.11    115.2  rated_power       0.6
   120.0    -0.3       0.9     2.06       2.06    115.3  rated_power       0.3
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Start with the volume down.
exit 0
```

- **cone mm** is with the protection and **no HPF mm** without it. Both have their minimum near the tuning of 28 Hz.
- **max SPL** is at 1 m in half space, where the cone reaches Xmax or the driver its rated power. Below about 23 Hz it is the cone that ends it.

## Why a ported subwoofer needs a high-pass

At Fb the air in the port moves strongly and holds the cone, so that the cone hardly moves. Below Fb the port is only a hole: the air goes out of it as
the cone goes in. There is no air spring left, **the cone is unloaded**, and it moves further and further while hardly any sound comes out. In the table above, the cone
moves 5.3 times as far at 18.9 Hz without a high-pass as at the tuning. At 5 Hz it would be 39.2 mm, for a driver with 14 mm. Turntable rumble, a door or a film effect is enough.

So a ported box must have a subsonic high-pass of at least **max(18.0 Hz, 0.7 Fb)**. This is not a recommendation: without it there is no report and no configuration.
A lower value is **refused and never raised for you**, because then you would not know what your system does.

| Fb | Lowest high-pass |
|---|---|
| 20 Hz | 18.0 Hz |
| 24 Hz | 18.0 Hz |
| 28 Hz | 19.6 Hz |
| 35 Hz | 24.5 Hz |

```sh
python3 -m garage_audio.subwoofer_enclosure_alignment_engine analyze --preset unsafe_ported_no_subsonic; echo "exit $?"
```

```text
error: dsp.subsonic_hpf_hz: is mandatory for a ported box and must be at least 19.6 Hz, the higher of 18 Hz and 0.7 of the tuning of 28 Hz
exit 2
```

```sh
python3 -m garage_audio.subwoofer_enclosure_alignment_engine analyze --preset unsafe_ported_subsonic_below_floor --json; echo "exit $?"
```

```json
{
  "schema_version": 1,
  "kind": "subwoofer_enclosure_alignment",
  "verdict": "fail",
  "ok": false,
  "refused": true,
  "error": {
    "code": "unsafe_highpass",
    "message": "dsp.subsonic_hpf_hz: 15 Hz is refused, it must be at least 19.6 Hz, the higher of 18 Hz and 0.7 of the tuning of 28 Hz"
  }
}
error: dsp.subsonic_hpf_hz: 15 Hz is refused, it must be at least 19.6 Hz, the higher of 18 Hz and 0.7 of the tuning of 28 Hz
exit 2
```

The floor is a minimum. Whether it is enough at your power is what `cone_excursion` tells; both ported presets use a higher value.

## Port noise and pipe resonance

**Length.** L = c^2 Sp / ((2 pi Fb)^2 Vb) - k d, with metres, square metres and cubic metres, c = 343 m/s, and the report in cm. Sp is the area of all ports
together and d the diameter of one. The air at the ends moves too, which is what k d takes off:

| `port_ends` | k | Port |
|---|---|---|
| `one_flanged` (default) | 0.732 | One end flush in the panel, the other free in the box |
| `both_flanged` | 0.85 | Both ends flush in a panel |

Cut the port a little long, measure the tuning and shorten it. `volume_liters` is the net volume: take off the driver, the braces and the port with its walls.

**Chuffing.** From 17 m/s or Mach 0.05 the air can become turbulent at the ends and makes noise. It is a warning. From Mach 0.10 the port compresses, and the check fails.
The speed goes with 1 / area: twice the area is half the speed. But a port with twice the area must be about twice as long for the same tuning.

**Pipe resonance.** The port is also an organ pipe that is open at both ends. It resonates at c / (2 L_eff), where L_eff is its length with the end corrections. If that is
below three times the crossover, music can still excite it, and it is a warning. So a port has a largest useful size as well as a smallest one. The 15 inch preset
needs a crossover of 70 Hz for that reason:

```sh
python3 -m garage_audio.subwoofer_enclosure_alignment_engine analyze --preset ported_15in_high_output_24hz; echo "exit $?"
```

```text
Subwoofer enclosure alignment: PASS (ported_15in_high_output_24hz)
  Driver           Fs 24 Hz, Qts 0.32, Vas 260 L, Xmax 16 mm, 700 W
  EBP              70.6 Hz, recommended box: either
  Box              ported, 190 L, Fb 24 Hz, alpha 1.368, h 1.000, QL 7
  Alignment        F3 29.4 Hz
  Port             2 x 13.0 cm, 62.8 cm long, pipe resonance 237 Hz
  Port air         12.0 m/s (Mach 0.035) at 24.3 Hz
  Group delay      at most 25.0 ms at 21.8 Hz (box alone)
  Cone             10.4 mm at 35.4 Hz; without high-pass 45.7 mm at 5.0 Hz
  Protection       high-pass 21 Hz, limiter -2 dBFS, 400 W at 0 dBFS
Checks:
  [PASS] enclosure_type: The EBP of 70.6 Hz suggests: either. The box is ported.
  [PASS] cone_excursion: The cone moves 10.4 mm one-way at 35.4 Hz, 65 % of Xmax (16 mm).
  [PASS] rated_power: The driver gets up to 318 W and is rated for 700 W.
  [PASS] subsonic_highpass: The high-pass at 21 Hz meets the floor of 18 Hz. Without it the cone would move 45.7 mm at 5.0 Hz, below the tuning of 24 Hz.
  [PASS] port_velocity: The air in the port reaches 12.0 m/s (Mach 0.035) at 24.3 Hz; it can chuff from 17 m/s.
  [PASS] port_length: Each port is 62.8 cm long.
  [PASS] pipe_resonance: The port resonates like an organ pipe at 237 Hz; 3 times the crossover is 210 Hz.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Start with the volume down.
exit 0
```

## CamillaDSP configuration

```sh
python3 -m garage_audio.subwoofer_enclosure_alignment_engine emit-yaml --preset ported_12in_garage_28hz_tuning; echo "exit $?"
```

```yaml
# Subwoofer protection: cut-only, limiter last. Calculated, not measured, and not applied.
# The devices are neutral pipes: put your own capture and playback devices in their place.
# There is no crossover in it. Keep the limiter as the last filter, and start with the volume down.
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Stdin
    channels: 2
    format: S32_LE
  playback:
    type: Stdout
    channels: 2
    format: S32_LE
filters:
  subsonic_highpass:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 23.0
      order: 4
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -2.0
      soft_clip: false
mixers:
  to_subwoofer:
    channels:
      in: 2
      out: 2
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: -6.0206
          - channel: 1
            gain: -6.0206
      - dest: 1
        sources:
          - channel: 0
            gain: -6.0206
          - channel: 1
            gain: -6.0206
pipeline:
  - type: Mixer
    name: to_subwoofer
  - type: Filter
    channels: [0, 1]
    names: [subsonic_highpass, output_limiter]
exit 0
```

- Both inputs are mixed to mono at -6.02 dB each, so that the sum cannot go above full scale. Both outputs carry the same signal.
- Then follow the high-pass, the gain, the EQ cuts and the shelf, as far as they are used, and the limiter is always last.
- The text is read back and checked by the [DSP linter](dsp-linter.md), for a ported box with its tuning. Unless that is a pass with no violation and no warning, nothing is printed.
- The devices are neutral pipes. Put your own in their place, and **add the low-pass of your crossover**, which is not in it.

## Your own system

```json
{
  "name": "my subwoofer",
  "driver": {"fs_hz": 26.0, "qts": 0.38, "qes": 0.42, "vas_liters": 95.0, "xmax_mm": 13.0, "sd_cm2": 485.0, "pe_rms_watts": 300.0, "re_ohm": 3.5},
  "enclosure": {"type": "ported", "volume_liters": 90.0, "tuning_hz": 26.0, "port_diameter_cm": 14.0},
  "dsp": {"amp_watts": 180.0, "subsonic_hpf_hz": 22.0, "gain_db": -1.0, "limiter_dbfs": -2.0}
}
```

Save it as `sub.json` and run `python3 -m garage_audio.subwoofer_enclosure_alignment_engine analyze --input sub.json`.

| Field | Limits | Meaning |
|---|---|---|
| `driver.fs_hz` | 8 to 120 Hz | Resonance in free air |
| `driver.qts` | 0.1 to 2 | Total Q |
| `driver.qes` | 0.1 to 5, optional | Electrical Q, not below Qts. Needed for the EBP |
| `driver.vas_liters` | 1 to 2000 L | |
| `driver.xmax_mm` | 0.5 to 60 mm | **One-way**. Halve a peak-to-peak value |
| `driver.sd_cm2` | 20 to 5000 cm^2 | Cone area |
| `driver.pe_rms_watts` | 5 to 10000 W | Continuous rating, not the "max" on the box |
| `driver.re_ohm` | 0.5 to 32 ohm | Resistance of the coil, for the voltage in the report |
| `driver.sensitivity_db_1w1m` | 70 to 105 dB, optional | Otherwise it is calculated from Fs, Vas and Qes |
| `enclosure.type` | `sealed`, `ported` | |
| `enclosure.volume_liters` | 2 to 3000 L | Net volume |
| `enclosure.tuning_hz` | 10 to 80 Hz | Ported only, like all that follow |
| `enclosure.port_diameter_cm` | 2 to 60 cm | Of one port. State either this or the area |
| `enclosure.port_area_cm2` | 3 to 3000 cm^2 | Of one port, for one that is not round |
| `enclosure.port_count` | 1 to 8 | |
| `enclosure.port_ends` | see [above](#port-noise-and-pipe-resonance) | |
| `enclosure.ql` | from 2 | Leakage loss, 7 by default |
| `dsp.amp_watts` | 1 to 20000 W | Power at 0 dBFS, by default the rating of the driver |
| `dsp.crossover_hz` | 30 to 250 Hz | 80 by default, only for the pipe resonance |
| `dsp.gain_db`, `dsp.shelf_gain_db` | -40 to **0** dB | |
| `dsp.eq` | up to 16 | `[{"freq_hz": 45.0, "gain_db": -3.0, "q": 1.0}]`, each gain -40 to **0** dB |
| `dsp.shelf_freq_hz`, `dsp.shelf_q` | 10 to 200 Hz, Q 0.1 to **0.7071** | Low shelf |
| `dsp.subsonic_hpf_hz` | **max(18, 0.7 Fb)** to 80 Hz | Mandatory for a ported box. For a sealed one 10 to 80 Hz, or 0 for none |
| `dsp.subsonic_hpf_order` | 2 or 4 | 4 by default |
| `dsp.limiter_dbfs` | **-12.0 to -0.1** dBFS | -1.0 by default |

## Checks

| Check | Warns | Fails |
|---|---|---|
| `enclosure_type` | The EBP suggests the other kind of box | |
| `sealed_qtc` | Qtc above 1.2 | |
| `cone_excursion` | From 80 % of Xmax, at any frequency from 5 to 120 Hz | Above Xmax |
| `rated_power` | | Above the rating |
| `driver_parameters` | The stated sensitivity is more than 3 dB from the calculated one | |
| `subsonic_highpass` | Above Fb, where it takes away the bass of the port | Refused below the floor |
| `port_velocity` | From 17 m/s or Mach 0.05 | From Mach 0.10 |
| `port_length` | Longer than 1.5 times the edge of a cube of this volume | The length is zero or less |
| `pipe_resonance` | Below 3 times the crossover | |

## Safety bounds

These are refused with exit status 2 and never clamped:

- a ported box whose subsonic high-pass is missing, 0, `null` or below max(18.0 Hz, 0.7 Fb),
- a gain, EQ band or shelf above 0.0 dB,
- a shelf Q above 0.7071,
- a limiter outside of -12.0 to -0.1 dBFS,
- a driver or box value that is not a positive finite number within its limits, and an unknown kind of box,
- JSON with NaN, Infinity, the same key twice or an unknown field.

A design with the verdict `fail` has exit status 1 and gets no configuration either.

## Limits of the model

- It is a model at small signals. Near Xmax a real driver moves less or distorts, and a hot coil gets less power.
- Data sheet values for Fs, Qts and Vas can be off by 20 % and more, and they change as a driver is broken in.
- The levels are for 1 m in half space. A garage adds room gain and room modes. Measure at the bench where you listen.
- The group delay is that of the box alone. The high-pass adds its own.
- Mechanical limits, slot ports with shared walls, flares and passive radiators are not covered, see the pages at the top.
