# Subwoofer enclosure engine

Will this subwoofer survive its cabinet, its amplifier and your playlist? Type in the data sheet values, and one command answers: how deep it
plays, how far the cone moves at every frequency, how fast the air in the port gets, how loud it stays clean, and whether it is **protected**.
If every safety check passes, it also gives you the CamillaDSP configuration of the subwoofer channel, with the subsonic high-pass, the
crossover and the limiter already set.

The code is in `garage_audio/sub_enclosure_engine.py` (standard library only) and is used as a [command](#command) or
[from Python](#from-python).

**The safety rule: a ported subwoofer without a subsonic high-pass never gets a configuration.** Below its tuning nothing holds the cone. The
15 inch example on this page would move 42 mm at 10 Hz with a driver that can take 18.

It is advice only: it plays nothing, opens no audio device, writes no file and applies nothing. Every report is marked `"applied": false` and
`"live_sound_changed": false`. All numbers are calculated from the values you give, not measured.

## Who it is for

| You | Start with |
|---|---|
| Have a sealed subwoofer in the corner of a garage | [The 12 inch example](#a-sealed-12-inch-in-a-garage-corner) |
| Build or own a ported cabinet for a workshop | [The 15 inch example](#a-ported-15-inch-tuned-to-24-hz-in-a-workshop) |
| Have a data sheet and a saw, and want to check before you cut | [Your own driver](#your-own-driver) |
| Run CamillaDSP and need a safe subwoofer channel | [Deploy the configuration](#deploy-the-configuration) |

Other pages look at the same subwoofer from another side:

- The [enclosure advisor](enclosure-advisor.md) **designs** a cabinet: volume, tuning, port size and inside dimensions. Start there if you have no
  cabinet yet, then judge the result here. Its limits are not all the same: it recommends the high-pass at 0.8 times the tuning.
- The [driver excursion advisor](driver-excursion-advisor.md) and the [thermal compression advisor](thermal-compression-advisor.md) go deeper into
  the cone and into the heat of the voice coil.
- The [limiter advisor](limiter-advisor.md) and [gain staging](gain-staging.md) cover the way from the DSP to the amplifier.
- The [multi-subwoofer optimizer](multisub-optimizer.md) places several subwoofers in the room.

## Quick start

Run every command from the root of the checkout. Nothing has to be installed. **Try the presets now**; it takes a minute and cannot
make a sound:

```sh
python3 -m garage_audio.sub_enclosure_engine presets --all
```

```text
Presets:
  sealed_12in_garage_corner        PASS  12 inch sealed subwoofer in the corner of a garage
  ported_15in_24hz_workshop        PASS  15 inch subwoofer tuned to 24 Hz for a workshop
  ported_18in_pa_sub_35hz          PASS  18 inch PA subwoofer tuned to 35 Hz
  compact_8in_bench_sub            PASS  compact sealed 8 inch subwoofer under a workbench
  unprotected_ported_unload_fail   FAIL  the 15 inch ported subwoofer without a subsonic high-pass
  over_excursion_xmax_fail         FAIL  a protected ported subwoofer with too little Xmax for its power
  port_chuffing_velocity_warn      WARN  the 15 inch ported subwoofer with one 4 inch port
  positive_boost_rejected_fail     FAIL  a sealed subwoofer with a boost of 6 dB asked for
```

The three `FAIL` rows are there on purpose. They show what the engine refuses. Take the most common mistake, a ported subwoofer without a
subsonic high-pass:

```sh
python3 -m garage_audio.sub_enclosure_engine emit-yaml --preset unprotected_ported_unload_fail
```

```text
# Subwoofer enclosure unprotected_ported_unload_fail: FAIL. No configuration is given.
#   [FAIL] UNPROTECTED_PORTED_SUB_FAIL: The ported cabinet has no subsonic high-pass. Below 24 Hz nothing holds the cone.
#          Set a 24 dB/octave high-pass at 18 Hz or above.
#   [FAIL] OVER_EXCURSION_XMAX_FAIL: At 500 W the cone moves 42.44 mm at 10.0 Hz, 236 % of Xmax.
#          Set the bw4 high-pass to 18 Hz, or limit the power to 89.9 W and state that as pe_watts.
#   [PASS] PORT_VELOCITY_OK: At 500 W the air in the port reaches 14.5 m/s (Mach 0.042) at 21.8 Hz.
error: no configuration for unprotected_ported_unload_fail: UNPROTECTED_PORTED_SUB_FAIL, OVER_EXCURSION_XMAX_FAIL
```

There is no configuration in this output, only comments and the reasons, and the exit status is 1. The last line goes to stderr.

Every output on this page is complete and unchanged, and a test compares it with the real one.

## Examples

### A sealed 12 inch in a garage corner

A 12 inch driver in 30 liters net, 400 W, in the corner of a garage:

```sh
python3 -m garage_audio.sub_enclosure_engine analyze --preset sealed_12in_garage_corner
```

```text
Subwoofer enclosure sealed_12in_garage_corner: PASS
  Cabinet        sealed, alpha 2.000, Fc 43.3 Hz, Qtc 0.693
  F3             44.2 Hz
  Excursion      13.17 mm at 27.4 Hz and 400 W, 82 % of Xmax (14.90 mm without high-pass)
  Boundary gain  +18 dB in theory, +12 dB in practice (eighth_space_corner); max SPL is theoretical
  Protection     high-pass 20 Hz bw4, low-pass 80 Hz, limiter -1 dBFS, room gain -7 dB, trim 0 dB
       Hz  resp dB   hpf dB    phase    gd ms     X mm  port m/s  max SPL  limited by
    10.00   -25.49   -24.10    160.6     5.55    0.930         -     73.8  thermal_Pe
    11.22   -23.50   -20.12    158.2     5.61    1.468         -     79.8  thermal_Pe
    12.59   -21.52   -16.18    155.4     5.67    2.305         -     85.7  thermal_Pe
    14.13   -19.54   -12.33    152.2     5.75    3.579         -     91.5  thermal_Pe
    15.86   -17.58    -8.70    148.6     5.85    5.416         -     97.1  thermal_Pe
    17.79   -15.63    -5.50    144.5     5.95    7.774         -    102.3  thermal_Pe
    19.96   -13.71    -3.04    139.8     6.05   10.221         -    106.6  thermal_Pe
    22.40   -11.84    -1.47    134.4     6.15   12.070         -    110.1  thermal_Pe
    25.14   -10.02    -0.65    128.4     6.21   12.994         -    112.7  thermal_Pe
    28.21    -8.29    -0.27    121.5     6.22   13.153         -    114.8  thermal_Pe
    31.65    -6.68    -0.11    113.8     6.12   12.808         -    116.6  thermal_Pe
    35.52    -5.23    -0.04    105.5     5.88   12.116         -    118.1  thermal_Pe
    39.85    -3.96    -0.02     96.6     5.48   11.163         -    119.4  thermal_Pe
    44.72    -2.92    -0.01     87.4     4.92   10.016         -    120.5  thermal_Pe
    50.18    -2.08    -0.00     78.4     4.26    8.757         -    121.3  thermal_Pe
    56.31    -1.46    -0.00     69.8     3.57    7.477         -    121.9  thermal_Pe
    63.19    -1.00     0.00     61.8     2.91    6.258         -    122.4  thermal_Pe
    70.90    -0.68     0.00     54.6     2.32    5.157         -    122.7  thermal_Pe
    79.56    -0.46     0.00     48.1     1.83    4.200         -    122.9  thermal_Pe
    89.28    -0.31     0.00     42.5     1.43    3.393         -    123.1  thermal_Pe
   100.18    -0.21     0.00     37.5     1.12    2.726         -    123.2  thermal_Pe
   112.42    -0.15     0.00     33.1     0.87    2.182         -    123.3  thermal_Pe
   126.14    -0.10     0.00     29.3     0.68    1.742         -    123.3  thermal_Pe
   141.55    -0.07     0.00     26.0     0.53    1.388         -    123.3  thermal_Pe
   158.84    -0.05     0.00     23.0     0.42    1.105         -    123.4  thermal_Pe
   178.23    -0.04     0.00     20.4     0.33    0.879         -    123.4  thermal_Pe
   200.00    -0.03     0.00     18.2     0.26    0.699         -    123.4  thermal_Pe
Checks:
  [PASS] EXCURSION_OK: At 400 W the cone moves 13.17 mm at 27.4 Hz, 82 % of Xmax.
  [PASS] DSP_LINT_OK: The CamillaDSP configuration passes dsp_linter.
Read-only: nothing was played or applied. The figures come from a small-signal model of data sheet values. Start quietly, and measure the impedance to confirm the tuning before using full power.
```

What it says:

- **It is safe at its full 400 W.** The cone needs 82 % of its 16 mm at the worst frequency.
- `Qtc` 0.693 is close to the 0.707 of a flat response. The cabinet alone is 3 dB down at 44 Hz.
- The corner helps below that: up to 18 dB in theory, about 12 dB in a real garage. The configuration cuts 7 dB of it with a low shelf, so
  that the bass does not boom. That also spares the amplifier.
- The `max SPL` column uses the theoretical gain. With `--boundary-model practical` it is 6 dB lower here, and more honest.

### A ported 15 inch tuned to 24 Hz in a workshop

A 15 inch driver in 150 liters net, tuned to 24 Hz, 500 W, on the floor at a wall:

```sh
python3 -m garage_audio.sub_enclosure_engine analyze --preset ported_15in_24hz_workshop
```

```text
Subwoofer enclosure ported_15in_24hz_workshop: PASS
  Cabinet        ported, alpha 1.200, h 1.091, QB3 (h = 1.09 is near or above the 1.05 of a QB3 for this Qts)
  F3             23.7 Hz
  Excursion      12.11 mm at 33.9 Hz and 500 W, 67 % of Xmax (42.44 mm without high-pass)
  Port           12.5 m/s (Mach 0.037) at 23.9 Hz, 948 mm long
  Boundary gain  +12 dB in theory, +9 dB in practice (quarter_space_wall_floor); max SPL is theoretical
  Protection     high-pass 20 Hz bw4, low-pass 80 Hz, limiter -1 dBFS, room gain -4 dB, trim 0 dB
       Hz  resp dB   hpf dB    phase    gd ms     X mm  port m/s  max SPL  limited by
    10.00   -30.14   -24.10    288.8    18.27    2.647      0.51     67.7  thermal_Pe
    11.22   -26.32   -20.12    280.8    18.22    3.877      0.89     75.5  thermal_Pe
    12.59   -22.51   -16.18    271.8    18.40    5.548      1.54     83.3  thermal_Pe
    14.13   -18.68   -12.33    261.5    18.97    7.650      2.63     90.9  thermal_Pe
    15.86   -14.86    -8.70    249.4    20.10    9.881      4.40     98.4  thermal_Pe
    17.79   -11.06    -5.50    234.7    21.99   11.288      6.96    105.4  thermal_Pe
    19.96    -7.42    -3.04    216.6    24.48   10.256      9.95    111.5  thermal_Pe
    22.40    -4.24    -1.47    194.1    26.27    6.275     12.17    116.3  thermal_Pe
    25.14    -1.97    -0.65    168.7    24.79    5.438     12.30    119.4  thermal_Pe
    28.21    -0.79    -0.27    143.9    19.75    9.584     10.41    120.9  thermal_Pe
    31.65    -0.38    -0.11    123.0    14.21   11.819      7.87    121.5  thermal_Pe
    35.52    -0.31    -0.04    106.3    10.06   12.001      5.66    121.6  thermal_Pe
    39.85    -0.33    -0.02     93.0     7.28   11.116      4.01    121.6  thermal_Pe
    44.72    -0.35    -0.01     82.0     5.42    9.818      2.83    121.6  thermal_Pe
    50.18    -0.35    -0.00     72.7     4.13    8.432      2.01    121.6  thermal_Pe
    56.31    -0.34    -0.00     64.7     3.21    7.112      1.42    121.6  thermal_Pe
    63.19    -0.31     0.00     57.7     2.52    5.923      1.01    121.7  thermal_Pe
    70.90    -0.27     0.00     51.4     1.99    4.884      0.72    121.7  thermal_Pe
    79.56    -0.23     0.00     45.9     1.58    3.998      0.51    121.7  thermal_Pe
    89.28    -0.20     0.00     41.0     1.26    3.253      0.36    121.8  thermal_Pe
   100.18    -0.17     0.00     36.6     1.00    2.634      0.26    121.8  thermal_Pe
   112.42    -0.14     0.00     32.7     0.80    2.125      0.18    121.8  thermal_Pe
   126.14    -0.11     0.00     29.1     0.64    1.709      0.13    121.9  thermal_Pe
   141.55    -0.09     0.00     26.0     0.51    1.371      0.09    121.9  thermal_Pe
   158.84    -0.07     0.00     23.2     0.40    1.097      0.07    121.9  thermal_Pe
   178.23    -0.06     0.00     20.7     0.32    0.877      0.05    121.9  thermal_Pe
   200.00    -0.05     0.00     18.4     0.26    0.700      0.03    121.9  thermal_Pe
Checks:
  [PASS] SUBSONIC_HPF_OK: The subsonic high-pass at 20 Hz is not below the floor of 18 Hz.
  [PASS] EXCURSION_OK: At 500 W the cone moves 12.11 mm at 33.9 Hz, 67 % of Xmax.
  [PASS] PORT_VELOCITY_OK: At 500 W the air in the port reaches 12.5 m/s (Mach 0.037) at 23.9 Hz.
  [PASS] DSP_LINT_OK: The CamillaDSP configuration passes dsp_linter.
Read-only: nothing was played or applied. The figures come from a small-signal model of data sheet values. Start quietly, and measure the impedance to confirm the tuning before using full power.
```

What it says:

- **The high-pass at 20 Hz makes the difference**: 12.11 mm with it, 42.44 mm without it, and the driver can take 18.
- The cone moves least near 24 Hz, where the port does the work, and most at 34 Hz.
- The air in the port stays at 12.5 m/s, below the 17 m/s at which it can be heard. The price is a large port: 325 cm2 and **948 mm long**. It has
  to be folded, and its volume comes on top of the 150 liters.

What if you use one 4 inch pipe instead? It is short and easy to build, and it chuffs:

```sh
python3 -m garage_audio.sub_enclosure_engine analyze --preset port_chuffing_velocity_warn --points 5
```

```text
Subwoofer enclosure port_chuffing_velocity_warn: WARN
  Cabinet        ported, alpha 1.200, h 1.091, QB3 (h = 1.09 is near or above the 1.05 of a QB3 for this Qts)
  F3             23.7 Hz
  Excursion      12.11 mm at 33.9 Hz and 500 W, 67 % of Xmax (42.44 mm without high-pass)
  Port           50.3 m/s (Mach 0.147) at 23.9 Hz, 193 mm long
  Boundary gain  +12 dB in theory, +9 dB in practice (quarter_space_wall_floor); max SPL is theoretical
  Protection     high-pass 20 Hz bw4, low-pass 80 Hz, limiter -1 dBFS, room gain -4 dB, trim 0 dB
       Hz  resp dB   hpf dB    phase    gd ms     X mm  port m/s  max SPL  limited by
    10.00   -30.14   -24.10    288.8    18.27    2.647      2.06     67.7  thermal_Pe
    21.15    -5.75    -2.15    205.9    25.62    8.508     45.15    105.6  port_velocity_limit
    44.72    -0.35    -0.01     82.0     5.42    9.818     11.37    121.6  thermal_Pe
    94.57    -0.18     0.00     38.7     1.12    2.929      1.23    121.8  thermal_Pe
   200.00    -0.05     0.00     18.4     0.26    0.700      0.13    121.9  thermal_Pe
Checks:
  [PASS] SUBSONIC_HPF_OK: The subsonic high-pass at 20 Hz is not below the floor of 18 Hz.
  [PASS] EXCURSION_OK: At 500 W the cone moves 12.11 mm at 33.9 Hz, 67 % of Xmax.
  [WARN] PORT_CHUFFING_VELOCITY_WARN: At 500 W the air in the port reaches 50.3 m/s (Mach 0.147) at 23.9 Hz. Above 17 m/s (Mach 0.05) it can be heard.
         Use at least 240 cm2 of port in all, and make the port longer to keep the tuning.
  [PASS] DSP_LINT_OK: The CamillaDSP configuration passes dsp_linter.
Read-only: nothing was played or applied. The figures come from a small-signal model of data sheet values. Start quietly, and measure the impedance to confirm the tuning before using full power.
```

And how does the excursion change with the volume? `excursion` gives it for 1 W and for a quarter, half and all of the rated power:

```sh
python3 -m garage_audio.sub_enclosure_engine excursion --preset ported_15in_24hz_workshop --points 8
```

```text
Subwoofer enclosure ported_15in_24hz_workshop: PASS
  Excursion in mm, one-way peak, behind the subsonic high-pass
       Hz        1 W     125 W     250 W     500 W  no filter
    10.00      0.118     1.324     1.872     2.647     42.439
    15.34      0.415     4.635     6.555     9.270     28.335
    23.54      0.215     2.408     3.405     4.816      5.431
    36.11      0.533     5.960     8.429    11.920     11.973
    55.39      0.326     3.647     5.158     7.294      7.295
    84.98      0.159     1.778     2.514     3.556      3.556
   130.37      0.072     0.802     1.135     1.605      1.605
   200.00      0.031     0.350     0.495     0.700      0.700
  Xmax is 18 mm; no filter is at the rated power.
Checks:
  [PASS] SUBSONIC_HPF_OK: The subsonic high-pass at 20 Hz is not below the floor of 18 Hz.
  [PASS] EXCURSION_OK: At 500 W the cone moves 12.11 mm at 33.9 Hz, 67 % of Xmax.
  [PASS] PORT_VELOCITY_OK: At 500 W the air in the port reaches 12.5 m/s (Mach 0.037) at 23.9 Hz.
  [PASS] DSP_LINT_OK: The CamillaDSP configuration passes dsp_linter.
Read-only: nothing was played or applied. The figures come from a small-signal model of data sheet values. Start quietly, and measure the impedance to confirm the tuning before using full power.
```

### Your own driver

Copy the values of the data sheet into a file, here `my-sub.json`:

```json
{
  "enclosure": "ported",
  "fs_hz": 28,
  "qts": 0.38,
  "vas_liters": 95,
  "sd_cm2": 500,
  "xmax_mm": 14,
  "pe_watts": 300,
  "re_ohm": 3.4,
  "vb_liters": 75,
  "fb_hz": 28,
  "port_area_cm2": 180,
  "port_flared": true,
  "placement": "quarter_space_wall_floor",
  "subsonic_hpf_hz": 24,
  "hpf_type": "bw4",
  "amp_watts": 600
}
```

`amp_watts` is what your amplifier really gives at 0 dBFS. **State it.** Without it, the engine assumes an amplifier that is just as strong as the
driver. Here it is twice as strong, so the limiter comes down to -3.1 dBFS:

```sh
python3 -m garage_audio.sub_enclosure_engine analyze --input my-sub.json --points 8
```

```text
Subwoofer enclosure: PASS
  Cabinet        ported, alpha 1.267, h 1.000, SBB4 (tuned to the driver, h = 1.00)
  F3             30.5 Hz
  Excursion      10.59 mm at 41.4 Hz and 300 W, 76 % of Xmax (40.20 mm without high-pass)
  Port           12.4 m/s (Mach 0.036) at 27.8 Hz, 784 mm long
  Boundary gain  +12 dB in theory, +9 dB in practice (quarter_space_wall_floor); max SPL is theoretical
  Protection     high-pass 24 Hz bw4, low-pass 80 Hz, limiter -3.1 dBFS, room gain -4 dB, trim 0 dB
       Hz  resp dB   hpf dB    phase    gd ms     X mm  port m/s  max SPL  limited by
    10.00   -35.99   -30.42    302.5    16.41    1.211      0.24     53.4  thermal_Pe
    15.34   -21.44   -15.67    269.8    17.81    5.141      1.96     82.7  thermal_Pe
    23.54    -8.14    -3.36    212.5    20.68    7.971     10.33    108.3  thermal_Pe
    36.11    -1.53    -0.16    134.0    12.24    9.657      8.85    118.1  thermal_Pe
    55.39    -0.45    -0.01     82.7     4.45    8.558      2.83    119.4  thermal_Pe
    84.98    -0.19     0.00     52.9     1.77    4.474      0.81    119.6  thermal_Pe
   130.37    -0.08     0.00     34.3     0.74    2.057      0.23    119.7  thermal_Pe
   200.00    -0.04     0.00     22.3     0.31    0.903      0.06    119.8  thermal_Pe
Checks:
  [PASS] SUBSONIC_HPF_OK: The subsonic high-pass at 24 Hz is not below the floor of 19.6 Hz.
  [PASS] EXCURSION_OK: At 300 W the cone moves 10.59 mm at 41.4 Hz, 76 % of Xmax.
  [PASS] PORT_VELOCITY_OK: At 300 W the air in the port reaches 12.4 m/s (Mach 0.036) at 27.8 Hz.
  [PASS] DSP_LINT_OK: The CamillaDSP configuration passes dsp_linter.
Read-only: nothing was played or applied. The figures come from a small-signal model of data sheet values. Start quietly, and measure the impedance to confirm the tuning before using full power.
```

Now change one value at a time and watch the verdict: `--vb-liters 100`, `--fb-hz 30`, `--placement eighth_space_corner` or `--no-hpf`.

## Command

```text
python3 -m garage_audio.sub_enclosure_engine COMMAND [options]
```

| Command | What it does |
|---|---|
| `analyze` | Response, phase, group delay, excursion, port air, clean level and all checks |
| `excursion` | Excursion over frequency at four powers, and without the high-pass |
| `emit-yaml` | The CamillaDSP configuration, only if no check fails |
| `presets` | Lists the presets; with `--all` it judges them too |

| Option | Meaning |
|---|---|
| `--preset NAME` | Start from a [preset](#presets) |
| `--input FILE` | A JSON object with the fields below; `-` is the standard input. At most 64 KiB and 8 levels deep |
| `--all` | Every preset. Not together with `--preset`, `--input` or values |
| `--json` | The whole report as JSON |
| `--points N` | Rows in the table, 2 to 200, default 27 (`analyze` and `excursion`) |
| `--no-hpf` | Takes the subsonic high-pass of the preset away |

An option replaces a value of `--input`, and that replaces one of `--preset`. In JSON the names have `_`, and on the command line `-`:
`fb_hz` is `--fb-hz`.

| Field | Meaning | Default |
|---|---|---|
| `enclosure` | `sealed` or `ported` | Needed |
| `fs_hz`, `qts`, `vas_liters`, `sd_cm2`, `xmax_mm`, `pe_watts`, `re_ohm` | Driver. `xmax_mm` is one way, `pe_watts` is RMS | Needed |
| `qes`, `qms` | Must agree with `qts` | `qms` 5 |
| `sensitivity_db` | At 1 W and 1 m in half space. Not at 2.83 V | Calculated |
| `vb_liters` | Net volume, without the driver and the port | Needed |
| `fb_hz`, `port_area_cm2` | Tuning, and the area of **one** port | Needed if ported |
| `port_count`, `port_flared`, `ql` | 1 to 8 ports, flared at both ends, leakage | 1, `false`, 7 |
| `placement` | `free_space`, `half_space_wall`, `quarter_space_wall_floor` or `eighth_space_corner` | `half_space_wall` |
| `boundary_model` | `theoretical` or `practical`, for the `max SPL` | `theoretical` |
| `power_watts` | Power for the tables. The checks always use at least `pe_watts` | `pe_watts` |
| `amp_watts` | Power of the amplifier at 0 dBFS | `pe_watts` |
| `subsonic_hpf_hz`, `hpf_type` | Subsonic high-pass, `lr4` or `bw4`, both 24 dB per octave | None, `lr4` |
| `lowpass_hz` | Crossover, Linkwitz-Riley, 24 dB per octave | 80 |
| `trim_db`, `room_tame_db` | Cuts: level, and a low shelf at 40 Hz | 0, and by `placement` |
| `limiter_dbfs` | Ceiling of the limiter | -1, or lower for a strong amplifier |
| `delay_ms`, `play_minutes`, `samplerate` | Delay, length of a session, rate | 0, 240, 48000 |

### Exit status

| Status | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`: at least one safety check failed. With `--all`, at least one preset, so this is normal there |
| 2 | Wrong arguments, a value that is not usable (also `NaN`, infinity or `true` for a number), or output that cannot be written |

The status stays the same if the output goes into `head` and the pipe closes early, so scripts can rely on it.

## Presets

| Preset | Cabinet | Verdict | What it shows |
|---|---|---|---|
| `sealed_12in_garage_corner` | Sealed, 30 liters, 400 W | PASS | A subwoofer in a corner, with the room gain cut |
| `ported_15in_24hz_workshop` | Ported, 150 liters, 24 Hz, 500 W | PASS | Deep bass with a high-pass at 20 Hz and a large port |
| `ported_18in_pa_sub_35hz` | Ported, 170 liters, 35 Hz, 800 W | PASS | Two ports and a high-pass at 30 Hz |
| `compact_8in_bench_sub` | Sealed, 12 liters, 120 W | PASS | A small box with a high-pass at 25 Hz to save the cone |
| `unprotected_ported_unload_fail` | Ported, 150 liters, 24 Hz, 500 W | FAIL | The same 15 inch without the high-pass |
| `over_excursion_xmax_fail` | Ported, 150 liters, 24 Hz, 500 W | FAIL | The same 15 inch with an Xmax of only 6 mm |
| `port_chuffing_velocity_warn` | Ported, 150 liters, 24 Hz, 500 W | WARN | The same 15 inch with one 4 inch port |
| `positive_boost_rejected_fail` | Sealed, 30 liters, 400 W | FAIL | A trim of +6 dB |

These are classes of drivers with plausible values, not products. **Use the values of your real driver before you cut wood or turn it up.**

## Physics

Small-signal Thiele-Small theory, with `c` = 343 m/s and air of 1.204 kg/m3.

```text
alpha = Vas / Vb                                  both cabinets
Fc    = Fs  * sqrt(1 + alpha)                     sealed
Qtc   = Qts * sqrt(1 + alpha)                     sealed
F3    = Fc  * sqrt((b + sqrt(b^2 + 4)) / 2)       sealed, with b = 1 / Qtc^2 - 2
h     = Fb / Fs                                   ported
v     = Sd * 2 * pi * f * X * |Uport / Ucone| / area of all ports
```

- **Response, phase and group delay** (`resp dB`, `phase`, `gd ms`) and **F3** are those of the cabinet alone, without filters and room.
- **Excursion** (`X mm`) and **port air** (`port m/s`) are peak values **behind** the subsonic high-pass. Both grow with the root of the power:
  four times the power moves the cone twice as far.
- **Power** means the voltage that gives this power in `re_ohm`.
- **`max SPL`** is the level of a sine wave at 1 m with the least of three powers: the rated power behind the high-pass (`thermal_Pe`), the power at
  Xmax (`mechanical_Xmax`), and the power at 17 m/s in the port (`port_velocity_limit`). `limited by` names it. The crossover and cuts are not counted.

| Placement | In theory | In practice | Default `room_tame_db` |
|---|---|---|---|
| `free_space` | 0 dB | 0 dB | 0 |
| `half_space_wall` | +6 dB | +5 dB | 0 |
| `quarter_space_wall_floor` | +12 dB | +9 dB | -4 |
| `eighth_space_corner` | +18 dB | +12 dB | -7 |

A ported cabinet gets the name of the first alignment that fits. These are rules of thumb around the published tables:

| Alignment | Rule |
|---|---|
| `boombox` | The response has a peak of 3 dB or more |
| `EBS` | `h` below 0.95: tuned below the driver, for extended bass |
| `SBB4` | `h` from 0.95 to 1.05: tuned to the driver |
| `QB3` | `h` nearer to `0.42 * Qts^-0.9` than to 1, or above it |
| `SC4` | What is left, between `SBB4` and `QB3` |

## Safety bounds

One `FAIL`, and there is no configuration. No option turns a check off.

| Check | Bound | Finding |
|---|---|---|
| Subsonic high-pass, ported | Needed, 24 dB per octave, at `max(18 Hz, 0.7 * Fb)` or above | `UNPROTECTED_PORTED_SUB_FAIL` |
| Excursion | Up to Xmax from 10 to 200 Hz at the rated power. Above 90 % it warns | `OVER_EXCURSION_XMAX_FAIL`, `EXCURSION_MARGIN_WARN` |
| Gain | 0 dB or below everywhere. No boost, however small | `POSITIVE_BOOST_REJECTED_FAIL` |
| Limiter | -12.0 to -0.1 dBFS | `LIMITER_OUT_OF_BOUNDS_FAIL` |
| Limiter and amplifier | Low enough for the rated power of the driver | `LIMITER_ABOVE_THERMAL_FAIL` |
| Power | Up to the rated power | `THERMAL_POWER_FAIL` |
| Delay | 0 to 20 ms | `DELAY_OUT_OF_BOUNDS_FAIL` |
| Session | Up to 240 minutes | `PLAY_CAP_EXCEEDED_FAIL` |
| Crossover | Above the subsonic high-pass | `CROSSOVER_BELOW_HPF_FAIL` |
| Finished configuration | Passes the [DSP linter](dsp-linter.md) | `DSP_LINT_FAIL` |
| Port air | Above 17 m/s (Mach 0.05) it warns | `PORT_CHUFFING_VELOCITY_WARN` |
| Port size | An area too small for the tuning warns | `PORT_LENGTH_WARN` |
| Sealed `Qtc` | Above 1 it warns | `HIGH_QTC_WARN` |
| Stated sensitivity | More than 4 dB from the calculated one warns | `SENSITIVITY_MISMATCH_WARN` |

Cuts and the limiter do not excuse too much excursion, because somebody can always turn up the amplifier. The engine cannot stop your music
after 240 minutes: that bound checks what you plan.

## Deploy the configuration

**Let the engine write the subwoofer channel for you**, instead of typing filters by hand. This is the whole file for the 15 inch example:

```sh
python3 -m garage_audio.sub_enclosure_engine emit-yaml --preset ported_15in_24hz_workshop
```

```yaml
# Subwoofer channel, from garage_audio.sub_enclosure_engine. Replace both device names, and set the
# format and channel counts of your interface. Cut-only: do not add a boost. Keep the limiter last.
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 1
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  subsonic_highpass:
    type: "BiquadCombo"
    parameters:
      type: "ButterworthHighpass"
      freq: 20.0
      order: 4
  crossover_lowpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyLowpass"
      freq: 80.0
      order: 4
  room_gain_tame:
    type: "Biquad"
    parameters:
      type: "Lowshelf"
      freq: 40.0
      q: 0.7071
      gain: -4.0
  sub_trim:
    type: "Gain"
    parameters:
      gain: 0.0
      inverted: false
      mute: false
  sub_delay:
    type: "Delay"
    parameters:
      delay: 0.0
      unit: "ms"
  safety_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
mixers:
  stereo_to_sub:
    channels:
      in: 2
      out: 1
    labels: ["sub"]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: -6.03
          - channel: 1
            gain: -6.03
pipeline:
  - type: "Mixer"
    name: "stereo_to_sub"
  - type: "Filter"
    channels: [0]
    names: ["subsonic_highpass", "crossover_lowpass", "room_gain_tame", "sub_trim", "sub_delay", "safety_limiter"]
```

The mixer turns left and right down by 6.03 dB each, so that the same bass in both adds up to just below 0 dB and never above.

1. **Write the file** with the values of *your* driver and *your* amplifier. Go on only if the exit status is 0:

   ```sh
   python3 -m garage_audio.sub_enclosure_engine emit-yaml --input my-sub.json > sub.yml && echo ready
   ```

   A `WARN` still gives a file, with the warning as a comment at its top. Read it.
2. **Set the devices.** Replace both `PLACEHOLDER` names, and set `format`, `channels` and `samplerate` to those of your interface. The number of
   playback channels must be the same as `out` of the last mixer.
3. **Or merge it into the configuration you have**: add an output for the subwoofer to your mixer, copy the filters, and copy the `Filter` step with
   the index of that output in `channels`. Keep the order, and keep `safety_limiter` last. Your main speakers need their own high-pass at the
   crossover.
4. **Check the file** before you load it, and check it again after every change by hand:

   ```sh
   camilladsp --check sub.yml
   ```

5. **Start quietly.** Turn the amplifier down, load the file, and play music at a low level. Check that the subwoofer plays, and only the subwoofer.
   Then turn up slowly and listen for knocking, rattling and chuffing.
6. **Set the delay** by measurement. If the subwoofer is the one that is late, delay the main speakers.

**Never test the subsonic high-pass with a loud tone below the tuning.** If the filter is missing, that is the tone that destroys the driver.

## From Python

```python
from garage_audio import sub_enclosure_engine

report = sub_enclosure_engine.analyze('ported_15in_24hz_workshop', {'amp_watts': 1000})
print(report['status'], report['protection']['limiter_dbfs'])
if report['ok']:
    print(report['camilladsp_yaml'])
```

`excursion_report` and `yaml_report` give the results of the other commands. A value that is not usable raises `SubEnclosureError`, a `ValueError`
with a `code`. An unsafe subwoofer is no error but a report with `"ok": false`.

## Limitations

- **A `PASS` means that the numbers fit, not that the subwoofer is safe at any volume.** Real drivers differ from their data sheets, often by 10 % or
  more.
- **Measure the finished cabinet.** Between its two impedance peaks a ported one has a minimum at the tuning. If the real tuning is higher than
  the stated one, the high-pass may be too low.
- It is a small-signal model. The inductance and heat of the voice coil, port compression and the stiffening of the suspension are not counted.
  Near Xmax and near 17 m/s the real level is lower than stated.
- The room is only the gain of its surfaces. Modes, leaks and doors change the bass by 10 dB and more from place to place.
- `max SPL` is for one sine wave at the rated power. Music has less power on average. Few amplifiers and drivers hold this for long.
- Excursion is checked from 10 Hz up. A sealed cabinet may go without a high-pass, but then lower frequencies are not covered.
- The port length is only calculated, not judged. The engine does not know whether it fits in the cabinet.
- Passive radiators, band-pass and horn cabinets and several drivers in one cabinet are not covered.
- **Levels are not a hearing limit.** Long listening at 85 dB and above can damage hearing. See the
  [hearing safety advisor](hearing-safety-advisor.md).

## Next step

1. Run `presets --all`, and look at the preset that is closest to your subwoofer.
2. Put your own data sheet into `my-sub.json`, and run `analyze` until the verdict is `PASS`.
3. Run `emit-yaml`, check the file, and give your subwoofer the protection it should have had from the first day.
