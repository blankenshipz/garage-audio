# Passive crossover network engine

Two speaker drivers, a handful of coils and capacitors, and one mistake that costs a tweeter. This engine works out a passive two-way
crossover with its Zobel network and L-pad, simulates it from 20 Hz to 20 kHz, and tells you **before you buy or solder anything** which
resistor will overheat, where the impedance dips, and whether the tweeter is crossed over too low.

Your first answer is one command away, with no hardware and nothing to install beyond Python and this repository:

```sh
python3 -m garage_audio.passive_crossover_network_engine design --preset two-way-bookshelf-lr2-2500hz
```

**It is read-only.** It opens no audio device, writes no file and applies no setting. **It is a calculation, not a measurement:** drivers are
modelled as a resistance and an inductance, without resonance, box or baffle. It gives you a sound first prototype, not a finished speaker.

## What it finds

| Question | How it is judged |
|---|---|
| Which parts do I need? | Exact, E12 and common commercial values for 1st, 2nd and 3rd order |
| Is the tweeter safe? | High-pass at 800 Hz or more and at least twice the tweeter resonance, or no parts at all |
| Can my amplifier drive it? | Impedance minimum of the whole network: WARN below 3.2 ohm, or 6.0 ohm for an amplifier made only for 8 ohm |
| Does the woofer roll off as planned? | With its real voice-coil inductance, with and without a Zobel network |
| Will the resistors survive? | Worst-case heat of each resistor, with at least 2.5 times derating |
| Are the old capacitors still good? | Type, age and voltage: polarized FAIL, electrolytic from 15 years WARN |

## Before you open a speaker

- **Switch the amplifier off, unplug it and disconnect the speaker wires.** Leave the amplifier itself closed.
- **Discharge the capacitors** with a resistor of about 100 ohm, 5 W for a few seconds, and check with a meter. No screwdriver.
- **Power resistors get hot.** Mount them with some distance to wood, damping material and wires.
- **Start quietly**, and measure the impedance of the finished network before you connect an amplifier.

## Quick start

Run everything from the root of the repository. First see which networks are built in:

```sh
python3 -m garage_audio.passive_crossover_network_engine presets
```

```text
PASS  two-way-bookshelf-lr2-2500hz     Bookshelf speaker, 6.5 inch woofer and dome tweeter
PASS  econowave-horn-lpad-1600hz       Waveguide with compression driver over a 12 inch woofer
WARN  vintage-garage-recap-audit       Vintage two-way with its first electrolytic capacitors
PASS  high-power-pa-shop-monitor       PA monitor for the shop, 15 inch woofer and horn
WARN  4ohm-impedance-dip-warning       4 ohm car speakers as garage speakers
WARN  uncompensated-high-le-woofer     High-inductance woofer without a Zobel network
FAIL  undersized-lpad-thermal-fail     Counterexample: 5 W L-pad resistors behind a 150 W amplifier
FAIL  unsafe-low-tweeter-hpf-fail      Counterexample: dome tweeter crossed over at 500 Hz
PASS  bessel-studio-nearfield-3000hz   Small nearfield monitor for the workbench
```

**Start from the preset that is closest to your speaker**, then replace its values with those of your drivers. Any option overrules the preset:

```sh
python3 -m garage_audio.passive_crossover_network_engine design --preset two-way-bookshelf-lr2-2500hz --crossover-hz 2800 --lpad-db 2
```

## Walkthroughs

### A bookshelf speaker for the garage

A 6.5 inch woofer, a dome tweeter with its resonance at 900 Hz, and a 50 W amplifier. 2500 Hz with 2nd-order Linkwitz-Riley (LR2) leaves
the tweeter a good distance to its resonance and needs only four crossover parts:

```sh
python3 -m garage_audio.passive_crossover_network_engine design --preset two-way-bookshelf-lr2-2500hz
```

```text
PASS: Bookshelf speaker, 6.5 inch woofer and dome tweeter
Order 2 linkwitz-riley at 2500 Hz, 8 ohm; tweeter polarity inverted
Low-pass:
  L1 series    1.0186 mH  E12 1  commercial 1  DCR 0.42 ohm
  C2 shunt     3.9789 uF  E12 3.9  commercial 4
High-pass:
  C1 series    3.9789 uF  E12 3.9  commercial 4
  L2 shunt     1.0186 mH  E12 1  commercial 1  DCR 0.42 ohm
Zobel: 8.00 ohm and 7.81 uF in series, across the woofer
L-pad: 3 dB, series 2.34 ohm, parallel 19.39 ohm, input 8.00 ohm
At crossover: woofer -5.95 dB, tweeter -10.47 dB, acoustic sum -0.67 dB
Checks:
  PASS    tweeter_hpf: tweeter high-pass 2500 Hz is inside the safety limit
  PASS    limiter: limiter -1 dBFS is inside the safety limit
  PASS    sweep: measurement sweep -18 dBFS is inside the safety limit
  PASS    identify: direct identify -26 dBFS is inside the safety limit
  PASS    playback: playback 180 min is inside the safety limit
  PASS    tweeter_fs: against twice the tweeter resonance, the high-pass 2500 Hz is inside the safety limit
  PASS    amplifier_load: the impedance minimum is 6.82 ohm at 20 Hz
  PASS    insertion_loss: the woofer inductors have 0.42 ohm and lose 0.55 dB
  PASS    part_values: the commercial parts are up to 1.8 % from the exact values
  PASS    built_hpf: with these parts the tweeter high-pass is at about 2516 Hz
  PASS    woofer_rolloff: the compensated woofer is at most +0.3 dB from the ideal low-pass
  PASS    capacitors: film capacitors, peak 32.0 V
  PASS    lpad_series: lpad series: dissipates 18.0 W at full power, 3.6 W continuous; use 20 W or more; the 20 W part is enough
  PASS    lpad_parallel: lpad parallel: dissipates 11.7 W at full power, 2.3 W continuous; use 15 W or more; the 20 W part is enough
  PASS    zobel: zobel: dissipates 6.4 W at full power, 1.3 W continuous; use 10 W or more; the 20 W part is enough
Read-only: calculated for ideal drivers without resonance, box or baffle. Measure the finished network, its impedance too, before playing loud.
```

How to read it:

- **Shopping list:** two 4 uF film capacitors and two 1 mH air-core coils, all within 2 % of the exact values.
- **The tweeter is inverted.** Connect its plus to the minus of the network. In LR2 both drivers are 180 degrees apart at the crossover, so with
  equal polarity they cancel there.
- **The tweeter is 3 dB more sensitive than the woofer**, so the L-pad takes 3 dB away. The acoustic sum already counts that in.
- **`continuous`** is what the resistors dissipate at the stated 10 W of real average power, the full power is a steady worst-case tone.

The Zobel network keeps the woofer looking like a resistor. Look at that part alone:

```sh
python3 -m garage_audio.passive_crossover_network_engine zobel --preset two-way-bookshelf-lr2-2500hz
```

```text
PASS (Zobel network only): Bookshelf speaker, 6.5 inch woofer and dome tweeter
Whole network: PASS
Zobel: 8.00 ohm and 7.81 uF in series, across the woofer
Low-pass in dB:  ideal  without Zobel  with Zobel
       2500 Hz     -6.02          -3.97       -5.99
       5000 Hz    -13.98          -3.17      -13.68
      10000 Hz    -24.61         -22.31      -24.57
      25000 Hz    -40.09         -39.73      -40.09
Checks:
  PASS    tweeter_hpf: tweeter high-pass 2500 Hz is inside the safety limit
  PASS    limiter: limiter -1 dBFS is inside the safety limit
  PASS    sweep: measurement sweep -18 dBFS is inside the safety limit
  PASS    identify: direct identify -26 dBFS is inside the safety limit
  PASS    playback: playback 180 min is inside the safety limit
  PASS    tweeter_fs: against twice the tweeter resonance, the high-pass 2500 Hz is inside the safety limit
  PASS    woofer_rolloff: at most +10.8 dB from the ideal low-pass without and +0.3 dB with the Zobel network
  PASS    zobel: zobel: dissipates 6.4 W at full power, 1.3 W continuous; use 10 W or more; the 20 W part is enough
Read-only: calculated for ideal drivers without resonance, box or baffle. Measure the finished network, its impedance too, before playing loud.
```

`zobel` and `lpad` judge only their own part and the safety limits, as the first line says. The second line is the verdict of the whole
network, so a good part cannot hide a bad network. That matters here, a woofer with 2 mH and no Zobel network:

```sh
python3 -m garage_audio.passive_crossover_network_engine zobel --preset uncompensated-high-le-woofer
```

```text
PASS (Zobel network only): High-inductance woofer without a Zobel network
Whole network: WARN; run design for the reasons
Zobel: 7.50 ohm and 35.56 uF in series, across the woofer
Low-pass in dB:  ideal  without Zobel  with Zobel
       2000 Hz     -3.01          -2.30       -3.27
       4000 Hz     -6.99          -2.37       -7.42
       8000 Hz    -12.30          -2.39      -12.83
      20000 Hz    -20.04          -2.40      -20.60
Checks:
  PASS    tweeter_hpf: tweeter high-pass 2000 Hz is inside the safety limit
  PASS    limiter: limiter -1 dBFS is inside the safety limit
  PASS    sweep: measurement sweep -18 dBFS is inside the safety limit
  PASS    identify: direct identify -26 dBFS is inside the safety limit
  PASS    playback: playback 180 min is inside the safety limit
  PASS    tweeter_fs: against twice the tweeter resonance, the high-pass 2000 Hz is inside the safety limit
  PASS    woofer_rolloff: at most +17.6 dB from the ideal low-pass without and -0.3 dB with the Zobel network
  SKIPPED zobel: zobel: dissipates 34.0 W at full power; use 100 W or more; not judged, as no rating is given
Read-only: calculated for ideal drivers without resonance, box or baffle. Measure the finished network, its impedance too, before playing loud.
```

Without it the woofer stops rolling off at about -2.4 dB and plays far into the range of the tweeter. The network as it is remains a WARN;
`design --preset uncompensated-high-le-woofer --zobel` is a PASS. `SKIPPED` means that you gave no rating to judge. The 100 W is no
mistake: a steady treble tone at full power would put 34 W into this resistor. Music does not, so state a realistic `--continuous-power-w`
and the advice follows it, but never below the worst case.

**Now design your own.** Save this as `my-speaker.json` and enter the data sheet values of your drivers:

```json
{
  "label": "Workbench two-way",
  "order": 2,
  "alignment": "linkwitz-riley",
  "crossover_hz": 2800,
  "impedance_ohm": 8,
  "woofer_re_ohm": 5.8,
  "woofer_le_mh": 0.6,
  "tweeter_re_ohm": 6.0,
  "tweeter_fs_hz": 1100,
  "zobel": true,
  "lpad_db": 4,
  "values": "e12",
  "amp_power_w": 40,
  "continuous_power_w": 8
}
```

```sh
python3 -m garage_audio.passive_crossover_network_engine design --input my-speaker.json
```

```text
PASS: Workbench two-way
Order 2 linkwitz-riley at 2800 Hz, 8 ohm; tweeter polarity inverted
Low-pass:
  L1 series    0.9095 mH  E12 1  commercial 0.9  DCR 0.42 ohm
  C2 shunt     3.5526 uF  E12 3.3  commercial 3.6
High-pass:
  C1 series    3.5526 uF  E12 3.3  commercial 3.6
  L2 shunt     0.9095 mH  E12 1  commercial 0.9  DCR 0.42 ohm
Zobel: 7.25 ohm and 11.41 uF in series, across the woofer
L-pad: 4 dB, series 2.95 ohm, parallel 13.68 ohm, input 8.00 ohm
At crossover: woofer -7.53 dB, tweeter -12.40 dB, acoustic sum -1.94 dB
Checks:
  PASS    tweeter_hpf: tweeter high-pass 2800 Hz is inside the safety limit
  PASS    tweeter_fs: against twice the tweeter resonance, the high-pass 2800 Hz is inside the safety limit
  PASS    amplifier_load: the impedance minimum is 6.22 ohm at 20 Hz
  PASS    insertion_loss: the woofer inductors have 0.42 ohm and lose 0.61 dB
  PASS    part_values: the e12 parts are up to 10.0 % from the exact values
  PASS    built_hpf: with these parts the tweeter high-pass is at about 2771 Hz
  PASS    woofer_rolloff: the compensated woofer is at most +0.0 dB from the ideal low-pass
  PASS    capacitors: film capacitors, peak 28.0 V
  SKIPPED lpad_series: lpad series: dissipates 17.3 W at full power, 3.5 W continuous; use 20 W or more; not judged, as no rating is given
  SKIPPED lpad_parallel: lpad parallel: dissipates 9.3 W at full power, 1.9 W continuous; use 10 W or more; not judged, as no rating is given
  SKIPPED zobel: zobel: dissipates 6.7 W at full power, 1.3 W continuous; use 10 W or more; not judged, as no rating is given
Read-only: calculated for ideal drivers without resonance, box or baffle. Measure the finished network, its impedance too, before playing loud.
```

### An Econowave horn with an L-pad

An Econowave-style speaker puts a compression driver on a waveguide over a 12 inch woofer. The driver is far more sensitive than the woofer,
10 dB in this preset, so most of the tweeter power has to go somewhere: into the L-pad.

```sh
python3 -m garage_audio.passive_crossover_network_engine lpad --preset econowave-horn-lpad-1600hz
```

```text
PASS (L-pad only): Waveguide with compression driver over a 12 inch woofer
Whole network: PASS
L-pad: 10 dB, series 5.47 ohm, parallel 3.70 ohm, input 8.00 ohm
Checks:
  PASS    tweeter_hpf: tweeter high-pass 1600 Hz is inside the safety limit
  PASS    limiter: limiter -1 dBFS is inside the safety limit
  PASS    sweep: measurement sweep -18 dBFS is inside the safety limit
  PASS    identify: direct identify -26 dBFS is inside the safety limit
  PASS    playback: playback 180 min is inside the safety limit
  PASS    tweeter_fs: against twice the tweeter resonance, the high-pass 1600 Hz is inside the safety limit
  PASS    lpad_series: lpad series: dissipates 71.5 W at full power, 8.9 W continuous; use 100 W or more; the 100 W part is enough
  PASS    lpad_parallel: lpad parallel: dissipates 25.6 W at full power, 3.2 W continuous; use 50 W or more; the 50 W part is enough
Read-only: calculated for ideal drivers without resonance, box or baffle. Measure the finished network, its impedance too, before playing loud.
```

The driver still sees its 8 ohm, so the crossover frequency does not move. But the series resistor takes over 70 W of a 100 W tone. **This is
where the popular 5 W and 10 W resistors burn:**

```sh
python3 -m garage_audio.passive_crossover_network_engine lpad --preset undersized-lpad-thermal-fail
```

```text
FAIL (L-pad only): Counterexample: 5 W L-pad resistors behind a 150 W amplifier
Whole network: FAIL; run design for the reasons
L-pad: 6 dB, series 3.99 ohm, parallel 8.04 ohm, input 8.00 ohm
Checks:
  PASS    tweeter_hpf: tweeter high-pass 2200 Hz is inside the safety limit
  PASS    limiter: limiter -1 dBFS is inside the safety limit
  PASS    sweep: measurement sweep -18 dBFS is inside the safety limit
  PASS    identify: direct identify -26 dBFS is inside the safety limit
  PASS    playback: playback 180 min is inside the safety limit
  PASS    tweeter_fs: against twice the tweeter resonance, the high-pass 2200 Hz is inside the safety limit
  FAIL    lpad_series: lpad series: dissipates 80.7 W at full power; use 300 W or more; the 5 W part is UNDERSIZED and will overheat
  FAIL    lpad_parallel: lpad parallel: dissipates 39.5 W at full power; use 100 W or more; the 5 W part is UNDERSIZED and will overheat
Read-only: calculated for ideal drivers without resonance, box or baffle. Measure the finished network, its impedance too, before playing loud.
```

If a rating is hard to buy, share the heat: four equal resistors, two in series and two such pairs in parallel, have the same resistance and
four times the rating. Then look at the whole speaker:

```sh
python3 -m garage_audio.passive_crossover_network_engine analyze --preset econowave-horn-lpad-1600hz --points 13
```

```text
PASS: Waveguide with compression driver over a 12 inch woofer
Order 3 butterworth at 1600 Hz, 8 ohm; tweeter polarity normal
Low-pass:
  L1 series    1.1937 mH  E12 1.2  commercial 1.2  DCR 0.47 ohm
  C2 shunt    16.5786 uF  E12 18  commercial 16
  L3 series    0.3979 mH  E12 0.39  commercial 0.4  DCR 0.24 ohm
High-pass:
  C1 series    8.2893 uF  E12 8.2  commercial 8.2
  L2 shunt     0.5968 mH  E12 0.56  commercial 0.6  DCR 0.31 ohm
  C3 series   24.8680 uF  E12 27  commercial 25
Zobel: 7.75 ohm and 11.65 uF in series, across the woofer
L-pad: 10 dB, series 5.47 ohm, parallel 3.70 ohm, input 8.00 ohm
At crossover: woofer -2.97 dB, tweeter -14.24 dB, acoustic sum -1.39 dB
Low-pass in dB:  ideal  without Zobel  with Zobel
       1600 Hz     -3.01           3.49       -2.61
       3200 Hz    -18.13         -19.03      -18.28
       6400 Hz    -36.12         -33.31      -36.28
      16000 Hz    -60.00         -49.82      -60.25
       Hz   woofer  tweeter      sum      ohm
       20    -0.95  -112.24    -0.95     6.91
       36    -0.95  -101.75    -0.95     6.92
       63    -0.97   -90.47    -0.97     6.95
      112    -1.02   -77.90    -1.02     7.04
      200    -1.17   -64.09    -1.17     7.30
      356    -1.53   -49.56    -1.55     8.05
      632    -2.06   -34.82    -2.15     9.64
     1125    -1.89   -20.69    -2.22     8.89
     2000    -6.68   -12.07    -0.98     8.15
     3557   -20.83   -10.49    -0.43     7.90
     6325   -35.77   -10.15    -0.14     7.71
    11247   -50.82    -9.83     0.18     7.77
    20000   -65.86    -9.27     0.73     8.02
Checks:
  PASS    tweeter_hpf: tweeter high-pass 1600 Hz is inside the safety limit
  PASS    limiter: limiter -1 dBFS is inside the safety limit
  PASS    sweep: measurement sweep -18 dBFS is inside the safety limit
  PASS    identify: direct identify -26 dBFS is inside the safety limit
  PASS    playback: playback 180 min is inside the safety limit
  PASS    tweeter_fs: against twice the tweeter resonance, the high-pass 1600 Hz is inside the safety limit
  PASS    amplifier_load: the impedance minimum is 6.91 ohm at 20 Hz
  PASS    insertion_loss: the woofer inductors have 0.71 ohm and lose 0.94 dB
  PASS    part_values: the commercial parts are up to 3.5 % from the exact values
  PASS    built_hpf: with these parts the tweeter high-pass is at about 1600 Hz
  PASS    woofer_rolloff: the compensated woofer is at most +0.4 dB from the ideal low-pass
  PASS    capacitors: film capacitors, peak 55.7 V
  PASS    lpad_series: lpad series: dissipates 71.5 W at full power, 8.9 W continuous; use 100 W or more; the 100 W part is enough
  PASS    lpad_parallel: lpad parallel: dissipates 25.6 W at full power, 3.2 W continuous; use 50 W or more; the 50 W part is enough
  PASS    zobel: zobel: dissipates 25.1 W at full power, 3.1 W continuous; use 50 W or more; the 100 W part is enough
Read-only: calculated for ideal drivers without resonance, box or baffle. Measure the finished network, its impedance too, before playing loud.
```

The `sum` column stays between -2.2 and +0.7 dB, and the impedance never drops below 6.9 ohm. The `tweeter` column is the voltage at
the driver, L-pad included. A waveguide with constant directivity also loses treble on axis. That is not modelled: measure it, and cut
the rest in the DSP rather than boosting the treble.

### Recapping a vintage cabinet

The preset is a 42 year old two-way with its first non-polar electrolytic capacitors, which is a WARN. Often an earlier repair makes it worse:
somebody used the polarized capacitors that were at hand.

```sh
python3 -m garage_audio.passive_crossover_network_engine design --preset vintage-garage-recap-audit --cap-type polarized_electrolytic
```

```text
FAIL: Vintage two-way with its first electrolytic capacitors
Order 1 butterworth at 3000 Hz, 8 ohm; tweeter polarity normal
Low-pass:
  L1 series    0.4244 mH  E12 0.39  commercial 0.45  DCR 0.24 ohm
High-pass:
  C1 series    6.6315 uF  E12 6.8  commercial 6.8
Zobel: 8.50 ohm and 5.54 uF in series, across the woofer
L-pad: 2 dB, series 1.65 ohm, parallel 30.90 ohm, input 8.00 ohm
At crossover: woofer -3.09 dB, tweeter -5.35 dB, acoustic sum 0.02 dB
Checks:
  PASS    tweeter_hpf: tweeter high-pass 3000 Hz is inside the safety limit
  PASS    limiter: limiter -1 dBFS is inside the safety limit
  PASS    sweep: measurement sweep -18 dBFS is inside the safety limit
  PASS    identify: direct identify -26 dBFS is inside the safety limit
  PASS    playback: playback 180 min is inside the safety limit
  PASS    tweeter_fs: against twice the tweeter resonance, the high-pass 3000 Hz is inside the safety limit
  PASS    amplifier_load: the impedance minimum is 6.74 ohm at 9328 Hz
  PASS    insertion_loss: the woofer inductors have 0.24 ohm and lose 0.30 dB
  PASS    part_values: the e12 parts are up to 8.1 % from the exact values
  PASS    built_hpf: with these parts the tweeter high-pass is at about 2926 Hz
  PASS    woofer_rolloff: the compensated woofer is at most +0.6 dB from the ideal low-pass
  FAIL    capacitors: polarized electrolytic capacitors must not carry AC; use film or non-polar ones; electrolytic capacitors 42 years old have drifted or dried out; replace them
  PASS    lpad_series: lpad series: dissipates 7.4 W at full power, 1.2 W continuous; use 10 W or more; the 10 W part is enough
  PASS    lpad_parallel: lpad parallel: dissipates 5.4 W at full power, 0.9 W continuous; use 10 W or more; the 10 W part is enough
  PASS    zobel: zobel: dissipates 6.5 W at full power, 1.1 W continuous; use 10 W or more; the 25 W part is enough
Read-only: calculated for ideal drivers without resonance, box or baffle. Measure the finished network, its impedance too, before playing loud.
```

A crossover carries AC, and a polarized capacitor may dry out, vent or short on it. A short circuit leaves the tweeter without
protection. What does new film improve? Save both states as `recap.json`:

```json
{
  "before": {
    "label": "polarized, 42 years old",
    "order": 1, "crossover_hz": 3000, "woofer_re_ohm": 6.8, "woofer_le_mh": 0.4, "tweeter_re_ohm": 6.8, "tweeter_fs_hz": 1200,
    "zobel": true, "lpad_db": 2, "values": "e12", "amp_power_w": 30, "continuous_power_w": 5,
    "cap_type": "polarized_electrolytic", "cap_voltage_v": 50, "cap_age_years": 42
  },
  "after": {
    "label": "new film capacitors",
    "order": 1, "crossover_hz": 3000, "woofer_re_ohm": 6.8, "woofer_le_mh": 0.4, "tweeter_re_ohm": 6.8, "tweeter_fs_hz": 1200,
    "zobel": true, "lpad_db": 2, "values": "e12", "amp_power_w": 30, "continuous_power_w": 5,
    "cap_type": "film", "cap_voltage_v": 250, "cap_age_years": 0
  }
}
```

```sh
python3 -m garage_audio.passive_crossover_network_engine compare --input recap.json
```

```text
PASS: polarized, 42 years old -> new film capacitors
Result: better (FAIL -> PASS)
  min_impedance_ohm            7.04 ->      7.04
  insertion_loss_db            0.30 ->      0.30
  acoustic_sum_at_fc_db        0.07 ->      0.07
  hottest_resistor_w           7.38 ->      7.38
  rolloff_excess_db            0.58 ->      0.58
Read-only: calculated for ideal drivers without resonance, box or baffle. Measure the finished network, its impedance too, before playing loud.
```

The numbers are equal because the engine calculates with the printed values; it cannot know how far your old parts have drifted.

Checklist for the cabinet:

1. Photograph the crossover and note the wiring and the polarity of both drivers.
2. Read type, value and voltage of every capacitor. Replace every electrolytic one in both speakers, so that they stay alike.
3. Use film or new non-polar capacitors of the **same value** and at least the same voltage. Do not "upgrade" the value: a larger series
   capacitor lowers the tweeter high-pass.
4. Film has a lower series resistance than the old part. If the treble is now too loud, a small series resistor brings it back.
5. Measure the resistors. Replace those that are discolored or more than 10 % off.

### Refused: a tweeter at 500 Hz

Outside a hard safety limit there are no part values, in any command:

```sh
python3 -m garage_audio.passive_crossover_network_engine design --preset unsafe-low-tweeter-hpf-fail
```

```text
FAIL: Counterexample: dome tweeter crossed over at 500 Hz
Refused: outside a hard safety limit, so no part values are given.
Checks:
  FAIL    tweeter_hpf: tweeter high-pass 500 Hz is OUTSIDE the safety limit
  PASS    limiter: limiter -1 dBFS is inside the safety limit
  PASS    sweep: measurement sweep -18 dBFS is inside the safety limit
  PASS    identify: direct identify -26 dBFS is inside the safety limit
  PASS    playback: playback 180 min is inside the safety limit
  FAIL    tweeter_fs: against twice the tweeter resonance, the high-pass 500 Hz is OUTSIDE the safety limit
Read-only: calculated for ideal drivers without resonance, box or baffle. Measure the finished network, its impedance too, before playing loud.
```

### All presets side by side

```sh
python3 -m garage_audio.passive_crossover_network_engine compare --all
```

```text
preset                           verdict     min ohm    loss dB     sum dB      max W  excess dB
two-way-bookshelf-lr2-2500hz     PASS           6.82       0.55      -0.67      18.02       0.30
econowave-horn-lpad-1600hz       PASS           6.91       0.94      -1.39      71.50       0.40
vintage-garage-recap-audit       WARN           6.74       0.30       0.02       7.36       0.58
high-power-pa-shop-monitor       PASS           6.38       0.52      -0.19     200.44       0.20
4ohm-impedance-dip-warning       WARN           2.69       0.59       1.52      11.74      -0.02
uncompensated-high-le-woofer     WARN           6.33       0.45       1.91          -      17.64
undersized-lpad-thermal-fail     FAIL           6.86       0.60      -0.68      80.67       0.35
unsafe-low-tweeter-hpf-fail      FAIL              -          -          -          -          -
bessel-studio-nearfield-3000hz   PASS           6.71       0.38       1.64       6.39       0.66
```

`sum dB` is the acoustic sum at the crossover, `max W` the hottest resistor at full power, `excess dB` how far the woofer is above the
ideal roll-off. `compare --preset A --preset B` compares two of them.

## Reference

### Presets

| Preset | Verdict | What it shows |
|---|---|---|
| `two-way-bookshelf-lr2-2500hz` | PASS | The classic DIY two-way |
| `econowave-horn-lpad-1600hz` | PASS | A sensitive horn that needs a 10 dB L-pad |
| `vintage-garage-recap-audit` | WARN | Capacitors that are 42 years old |
| `high-power-pa-shop-monitor` | PASS | 300 W, iron-core coils and serious resistors |
| `4ohm-impedance-dip-warning` | WARN | Car speakers that dip below 3.2 ohm |
| `uncompensated-high-le-woofer` | WARN | What a missing Zobel network does |
| `undersized-lpad-thermal-fail` | FAIL | Counterexample: 5 W resistors behind 150 W |
| `unsafe-low-tweeter-hpf-fail` | FAIL | Counterexample: a dome tweeter at 500 Hz |
| `bessel-studio-nearfield-3000hz` | PASS | A Bessel network with its unequal high-pass and low-pass parts |

### Part values

`R` is the nominal impedance in ohm, `f` the crossover frequency in Hz, `w = 2 pi f`. Results are in henry and farad; multiply by 1000 for mH and by
1,000,000 for uF. Parts are numbered from the amplifier to the driver.

| Topology | Low-pass | High-pass | At `f` | Tweeter |
|---|---|---|---|---|
| 1st order Butterworth | L1 = R / w | C1 = 1 / (w R) | -3 dB | normal |
| 2nd order Linkwitz-Riley | L1 = 2 R / w, C2 = 0.5 / (w R) | C1 = 0.5 / (w R), L2 = 2 R / w | -6 dB | inverted |
| 2nd order Butterworth | L1 = 1.4142 R / w, C2 = 0.7071 / (w R) | C1 = 0.7071 / (w R), L2 = 1.4142 R / w | -3 dB | inverted |
| 2nd order Bessel | L1 = 1.3617 R / w, C2 = 0.4539 / (w R) | C1 = 0.7344 / (w R), L2 = 2.2032 R / w | -3 dB | inverted |
| 3rd order Butterworth | L1 = 1.5 R / w, C2 = 1.3333 / (w R), L3 = 0.5 R / w | C1 = 0.6667 / (w R), L2 = 0.75 R / w, C3 = 2 / (w R) | -3 dB | normal |

The Bessel high-pass is **not** built from the low-pass numbers. Copying them, as some tables do, puts the tweeter 7.2 dB down at the crossover, not 3 dB.

Exact values at 2500 Hz, L in mH and C in uF:

| Topology | R | Low-pass | High-pass |
|---|---|---|---|
| 1st order Butterworth | 4 | L1 0.255 | C1 15.915 |
| 1st order Butterworth | 8 | L1 0.509 | C1 7.958 |
| 2nd order Linkwitz-Riley | 4 | L1 0.509, C2 7.958 | C1 7.958, L2 0.509 |
| 2nd order Linkwitz-Riley | 8 | L1 1.019, C2 3.979 | C1 3.979, L2 1.019 |
| 2nd order Butterworth | 4 | L1 0.360, C2 11.254 | C1 11.254, L2 0.360 |
| 2nd order Butterworth | 8 | L1 0.720, C2 5.627 | C1 5.627, L2 0.720 |
| 2nd order Bessel | 4 | L1 0.347, C2 7.224 | C1 11.688, L2 0.561 |
| 2nd order Bessel | 8 | L1 0.693, C2 3.612 | C1 5.844, L2 1.122 |
| 3rd order Butterworth | 4 | L1 0.382, C2 21.221, L3 0.127 | C1 10.610, L2 0.191, C3 31.831 |
| 3rd order Butterworth | 8 | L1 0.764, C2 10.610, L3 0.255 | C1 5.305, L2 0.382, C3 15.915 |

Twice the frequency halves every value. Twice the impedance doubles L and halves C.

### Zobel network

`Rz = 1.25 Re` and `Cz = Le / Rz^2`, in series with each other and across the woofer. `Re` is the DC resistance of the voice coil, not the
nominal impedance.

| Re (ohm) | Le (mH) | Rz (ohm) | Cz (uF) | E12 Rz | E12 Cz |
|---|---|---|---|---|---|
| 3.2 | 0.3 | 4.00 | 18.75 | 3.9 | 18 |
| 3.2 | 0.5 | 4.00 | 31.25 | 3.9 | 33 |
| 5.6 | 0.5 | 7.00 | 10.20 | 6.8 | 10 |
| 5.6 | 1.0 | 7.00 | 20.41 | 6.8 | 22 |
| 6.4 | 0.5 | 8.00 | 7.81 | 8.2 | 8.2 |
| 6.4 | 1.0 | 8.00 | 15.62 | 8.2 | 15 |
| 6.4 | 2.0 | 8.00 | 31.25 | 8.2 | 33 |

### L-pad

`Rs = Z (1 - 10^(-dB/20))` in series, then `Rp = Z / (10^(dB/20) - 1)` across the tweeter. The input stays at `Z`. The heat is for 100 W into the
pad and a tweeter of its nominal impedance:

| Attenuation | Rs, 8 ohm | Rp, 8 ohm | Rs, 4 ohm | Rp, 4 ohm | Heat in Rs (W) | Heat in Rp (W) | Tweeter (W) |
|---|---|---|---|---|---|---|---|
| 1 dB | 0.87 | 65.56 | 0.43 | 32.78 | 10.9 | 9.7 | 79.4 |
| 2 dB | 1.65 | 30.90 | 0.82 | 15.45 | 20.6 | 16.3 | 63.1 |
| 3 dB | 2.34 | 19.39 | 1.17 | 9.70 | 29.2 | 20.7 | 50.1 |
| 4 dB | 2.95 | 13.68 | 1.48 | 6.84 | 36.9 | 23.3 | 39.8 |
| 6 dB | 3.99 | 8.04 | 2.00 | 4.02 | 49.9 | 25.0 | 25.1 |
| 8 dB | 4.82 | 5.29 | 2.41 | 2.65 | 60.2 | 24.0 | 15.8 |
| 10 dB | 5.47 | 3.70 | 2.74 | 1.85 | 68.4 | 21.6 | 10.0 |
| 12 dB | 5.99 | 2.68 | 3.00 | 1.34 | 74.9 | 18.8 | 6.3 |

### Resistor ratings

A resistor needs 2.5 times its dissipation, at `--continuous-power-w` if you state it and at full amplifier power otherwise. It also needs the full
worst case once.

| Rating | Verdict |
|---|---|
| At least 2.5 times the dissipation, and at least the worst case | PASS |
| At least the dissipation, but less than that | WARN |
| Below the dissipation | FAIL |
| Not given | SKIPPED, with the rating to buy |

| Dissipation | Minimum rating | Common size to buy |
|---|---|---|
| 2 W | 5 W | 5 W |
| 4 W | 10 W | 10 W |
| 8 W | 20 W | 20 W |
| 15 W | 37.5 W | 50 W |
| 20 W | 50 W | 50 W |
| 40 W | 100 W | 100 W |
| 75 W | 187.5 W | 200 W |

Capacitors need 1.5 times their peak voltage: below that is WARN, below the peak itself FAIL.

### Safety bounds

All ends are allowed. Outside any of them the verdict is FAIL, the exit code 1, and there are no part values. No option turns them off.

| Value | Allowed |
|---|---|
| Tweeter high-pass, which is the crossover frequency | 800 Hz or more, and at least 2 times `--tweeter-fs-hz` if given |
| EQ gain, `--eq TYPE:FREQ:GAIN[:Q]` | 0 dB or less |
| Shelf Q | 0.7071 or less |
| Limiter, `--limiter-dbfs` | -12.0 to -0.1 dBFS |
| Measurement sweep, `--sweep-dbfs` | -12.0 dBFS or less |
| Direct identify, `--identify-dbfs` | -20.0 dBFS or less |
| Sub delay, `--sub-delay-ms` | 0 to 20 ms |
| Playback, `--play-min` | 240 min or less |

The high-pass limit judges the design frequency. Rounded parts can move the real corner below it: at 800 Hz, 27 uF instead of 24.9 uF is about 737 Hz.
`built_hpf` then is a WARN. **800 Hz is a floor, not a recommendation;** most dome tweeters need 2000 Hz or more.

```sh
python3 -m garage_audio.passive_crossover_network_engine thresholds
```

```text
safety:
  min_tweeter_hpf_hz: 800
  min_tweeter_fs_ratio: 2
  max_eq_gain_db: 0
  max_shelf_q: 0.7071
  limiter_min_dbfs: -12
  limiter_max_dbfs: -0.1
  max_sweep_dbfs: -12
  max_identify_dbfs: -20
  min_sub_delay_ms: 0
  max_sub_delay_ms: 20
  max_playback_min: 240
amplifier_load:
  amp_4_ohm_warn_below_ohm: 3.2
  amp_4_ohm_fail_below_ohm: 2
  amp_8_ohm_warn_below_ohm: 6
  amp_8_ohm_fail_below_ohm: 4
parts:
  resistor_derating: 2.5
  cap_voltage_margin: 1.5
  cap_age_warn_years: 15
  rolloff_warn_db: 3
  insertion_loss_warn_db: 1
  part_deviation_warn_pct: 10
input:
  max_bytes: 1048576
  max_depth: 32
```

### Commands

| Command | What it does |
|---|---|
| `design` | Parts, polarity, power and judgement |
| `analyze` | `design` with the roll-off table and the response; `--points` sets its rows |
| `zobel` | The Zobel network and its effect; needs `--re-ohm` and `--le-mh` |
| `lpad` | The L-pad and its heat; `--attenuation-db`, `--amp-power-w` |
| `compare` | Two networks, or `--all` as a table |
| `presets` | The built-in networks; `--preset NAME` prints one in full, ready for `--input` |
| `thresholds` | Every limit |

Every command takes `--json`. The first four take `--preset`, `--input` (`-` is stdin) or `--all`. `COMMAND --help` lists the options.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | PASS or WARN |
| 1 | FAIL; for `compare`, of the second network; for `--all`, of any preset |
| 2 | Invalid input or wrong usage |
| 130 | Stopped with Ctrl-C |

A reader that stops early, such as `head`, changes no exit code and causes no message. For `zobel` and `lpad` the code is that of the part;
use `design` to gate a script on the whole network.

### JSON

```sh
python3 -m garage_audio.passive_crossover_network_engine zobel --re-ohm 6.4 --le-mh 0.5 --json
```

```json
{
  "schema_version": 1,
  "action": "zobel",
  "label": "custom network",
  "verdict": "PASS",
  "scope": "Zobel network only",
  "network_verdict": null,
  "refused": false,
  "checks": {},
  "recommendations": [],
  "zobel": {
    "re_ohm": 6.4,
    "le_mh": 0.5,
    "resistor_ohm": 8.0,
    "capacitor_uf": 7.8125,
    "resistor_e12_ohm": 8.2,
    "capacitor_e12_uf": 8.2
  },
  "rolloff": null,
  "resistors": [],
  "note": "Read-only: calculated for ideal drivers without resonance, box or baffle. Measure the finished network, its impedance too, before playing loud."
}
```

`network_verdict` is `null` here because there is no crossover frequency, so there is no network to judge. A refused value gives one line on
stderr, or with `--json` an object on stdout:

```sh
python3 -m garage_audio.passive_crossover_network_engine design --crossover-hz 2500 --impedance-ohm 5 --json
```

```json
{
  "error": {
    "code": "invalid_argument",
    "message": "impedance_ohm: must be one of 4, 6, 8, 16"
  }
}
```

`code` is `invalid_argument`, `missing_field`, `unknown_field`, `unknown_preset`, `unsupported_topology`, `conflict`, `invalid_input` (no valid JSON),
`input_unreadable` or `output_failed`, which is always on stderr. Wrong usage, such as an unknown option, always is one line on stderr.
Input is UTF-8 JSON of at most 1 MiB and 32 levels. Names that are there twice, NaN, infinities, and booleans or texts in place of numbers are refused.

### Python

```python
from garage_audio.passive_crossover_network_engine import design, get_preset

report = design({**get_preset('two-way-bookshelf-lr2-2500hz'), 'crossover_hz': 2800})
print(report['verdict'], report['load']['min_ohm'])
```

`analyze`, `zobel`, `lpad` and `compare` work the same way. An invalid value raises `CrossoverEngineError`.

## Which crossover tool to use

| You want | Use |
|---|---|
| A whole passive network with response, impedance and heat | This engine |
| A protection capacitor for a tweeter behind an active crossover | [Passive crossover advisor](passive-crossover-advisor.md), added in [#144](https://github.com/blankenshipz/garage-audio/pull/144) |
| Speaker wire and a passive crossover planned together | [Cabling and crossover guide](guides/passive-crossover-and-cabling-guide.md), added in [#202](https://github.com/blankenshipz/garage-audio/pull/202) |
| An active crossover in the DSP | [Crossover advisor](crossover-advisor.md) and [active bi-amp guide](guides/active-biamp-crossover-guide.md) |
| To know if the amplifier suits the speaker | [Amplifier matching](amp-matching.md) |

The advisor asks for other margins, twice the peak voltage and twice the resistor power. Where two tools differ, buy the larger part.

## Limits of this engine

- **Real drivers are not resistors.** The impedance peak at the tweeter resonance can upset a passive high-pass, and the drivers' own roll-off adds
  to the network. Measure and adjust.
- **The minimum impedance is that of the model.** Measure the finished speaker, too.
- **Zobel and L-pad parts are simulated with their exact values**, also with `--values e12`.
- **Two-way only**, without baffle step, notch filters or time alignment.
- **Coil resistance is typical of 18 AWG wire.** Enter that of your coil with `--inductor-dcr-ohm`.

## Contribute

**Try a preset today, enter your own drivers, and check your resistors before the next loud Saturday.** Then help the next builder:

- **Built one?** Open an [issue](https://github.com/blankenshipz/garage-audio/issues) with your network as JSON and the measured impedance. A
  prediction that was wrong is worth the most.
- **Do you know a speaker that others restore or build?** Send a preset as a [pull request](https://github.com/blankenshipz/garage-audio/pulls). Read
  [CONTRIBUTING](../CONTRIBUTING.md) first.
- **Did it save a tweeter?** Star the [repository](https://github.com/blankenshipz/garage-audio) and show it to your speaker-building friends.

The outputs and tables on this page are checked by the tests:

```sh
python3 -m unittest tests/passive_crossover_network_engine.py
```
