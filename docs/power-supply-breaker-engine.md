# Power supply and breaker engine

Will the breaker hold when the subwoofers and the shop vac run together? Which device goes on first? How large a UPS does
the mini-PC need? This engine answers from the command line, with the Python standard library only. The code is in
`garage_audio/power_supply_breaker_engine.py`.

It is read-only: it switches nothing, plays nothing and changes no setting. The figures are for planning. The nameplates,
your local code and a licensed electrician decide.

## Quick start

From a checkout of the repository, with nothing to install:

```sh
python3 -m garage_audio.power_supply_breaker_engine presets
python3 -m garage_audio.power_supply_breaker_engine analyze --preset dedicated-20a-garage-rack
python3 -m garage_audio.power_supply_breaker_engine sequence --preset dedicated-20a-garage-rack
python3 -m garage_audio.power_supply_breaker_engine ups --preset mini-pc-dac-ups-clean-shutdown
```

Then describe your own garage. `--load` takes a load preset and a quantity, and can be repeated:

```sh
python3 -m garage_audio.power_supply_breaker_engine analyze --circuit us-120v-20a-12awg --branch-length-m 12 \
  --load mini-pc --load usb-dac --load class-d-amp --load class-d-sub:2 --load shop-vac
```

| Command | Question it answers |
|---|---|
| `analyze` | Do the loads fit on the breaker, the wire and the extension cord? |
| `sequence` | How large is the inrush, and in which order do the devices go on and off? |
| `ups` | How much voltage is lost, and which UPS carries the computer to a clean shutdown? |
| `compare` | How do several presets, or one set of loads on several circuits, differ? |
| `presets` | Which example setups are there? |
| `thresholds` | Which limits, tables and assumptions are used? |

The exit status is 0 for PASS or WARN, 1 for FAIL and 2 for invalid values, so a script can stop on a bad plan. With
`--json` the result is JSON. If the reader of a pipe leaves early, as `head` does, the exit status stays the same.

## Why it matters for garage audio

- **A garage circuit is shared.** A shop vac takes most of a 15 A circuit before the music starts.
- **Amplifiers start hard.** A toroidal transformer can draw many times its running current for a moment. That trips a
  breaker that carries the music easily.
- **Order protects speakers.** A DAC or a computer that starts behind a live amplifier sends its thump to the drivers.
- **A sudden outage hurts the computer.** A small UPS gives it time to shut down. The amplifiers do not belong on it.

## All presets at a glance

```sh
python3 -m garage_audio.power_supply_breaker_engine compare --all; echo "exit $?"
```

```text
Comparison of presets: FAIL
  name                               analyze sequence  ups  cont A limit A  headroom  inrush    drop
  dedicated-20a-garage-rack             PASS     PASS PASS    3.40    16.0    78.8 %   2.93x  0.35 %
  shared-15a-with-shop-vac-warn         WARN     PASS PASS    3.29    12.0     2.4 %   4.60x  1.91 %
  shared-15a-table-saw-trip-fail        FAIL     FAIL PASS    1.89    12.0   -26.8 %  16.72x  2.56 %
  dual-sub-toroidal-inrush-warn         PASS     WARN PASS    4.20    16.0    73.7 %   9.01x  0.44 %
  eu-230v-16a-workshop                  PASS     PASS PASS    2.04    12.8    48.9 %   3.94x  0.99 %
  long-16awg-extension-cord-sag-fail    FAIL     WARN FAIL    1.06    16.0    19.8 %   7.87x 11.75 %
  mini-pc-dac-ups-clean-shutdown        PASS     PASS PASS    1.49    12.0    87.6 %   3.86x  0.21 %
  unsafe-breaker-wire-mismatch-fail     FAIL     FAIL FAIL    1.38    12.0    88.5 %   2.89x  0.19 %
  space-heater-continuous-fail          FAIL     PASS PASS   13.88    12.0   -15.7 %   4.68x  1.92 %
  amp-on-ups-fail                       PASS     PASS FAIL    2.23    16.0    86.1 %   2.87x  0.23 %
  gfci-bypass-request-fail              FAIL     FAIL FAIL    1.38    16.0    91.4 %   2.89x  0.14 %
Read-only: nothing was switched, changed or played. These are planning figures and not an electrical inspection. Keep the safety earth, the ground-fault protection and the breaker sizes as they are, and leave fixed wiring to a licensed electrician.
exit 1
```

`cont A` is the continuous load, `limit A` is 80 % of the breaker, and `inrush` is a multiple of the breaker rating for the
stated way of switching. The exit status is 1 because some of these presets show mistakes on purpose.

## Walkthroughs

### A dedicated 20 A circuit for the rack

This is the setup to aim for: the audio system has the circuit to itself.

```sh
python3 -m garage_audio.power_supply_breaker_engine analyze --preset dedicated-20a-garage-rack; echo "exit $?"
```

```text
Circuit load: PASS (dedicated-20a-garage-rack)
  Circuit: 120 V, 20 A breaker, 12awg, gfci_5ma
Loads:
  device                             W      VA   run A  peak A
  network-gear                     8.0    13.3    0.11    0.17  continuous
  mini-pc                         15.0    25.0    0.21    0.62  continuous
  usb-dac                          8.0    13.3    0.11    0.17  continuous
  class-d-amp                     89.2   127.5    1.06    7.18  continuous
  class-d-sub                    160.1   228.7    1.91    7.15  continuous
Breaker:
  Continuous 3.40 A of 16.0 A allowed (80 %)
  Continuous at 125 % plus the rest 4.25 A of 20 A, headroom 78.8 %
  All peaks at once 15.29 A
Wiring:
  Branch: 12 m of 12awg, 0.35 % drop at 3.40 A
  Total drop 0.35 %, 119.6 V at the load
Safety checks:
  [PASS] ac_safety_ground: always connected
  [PASS] ground_fault_protection: always in service
  [PASS] breaker_size: <= 20 A on 12awg
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] tweeter_hpf_hz: >= 800.0 Hz
  [PASS] sub_delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [PASS] SAFETY_BOUNDS_OK: Nothing stated defeats an electrical protection, and all stated levels, delays and times are within the safe bounds.
  [PASS] LOAD_WITHIN_LIMITS: 78.8 % of headroom is left.
  [PASS] VOLTAGE_DROP_OK: 0.35 % of voltage drop.
Read-only: nothing was switched, changed or played. These are planning figures and not an electrical inspection. Keep the safety earth, the ground-fault protection and the breaker sizes as they are, and leave fixed wiring to a licensed electrician.
exit 0
```

### A 15 A circuit shared with a shop vac

```sh
python3 -m garage_audio.power_supply_breaker_engine analyze --preset shared-15a-with-shop-vac-warn; echo "exit $?"
```

```text
Circuit load: WARN (shared-15a-with-shop-vac-warn)
  Circuit: 120 V, 15 A breaker, 14awg, gfci_5ma
Loads:
  device                             W      VA   run A  peak A
  mini-pc                         15.0    25.0    0.21    0.62  continuous
  usb-dac                          8.0    13.3    0.11    0.17  continuous
  class-d-amp                     89.2   127.5    1.06    7.18  continuous
  class-d-sub                    160.1   228.7    1.91    7.15  continuous
  shop-vac                      1200.0  1263.2   10.53   11.40
Breaker:
  Continuous 3.29 A of 12.0 A allowed (80 %)
  Continuous at 125 % plus the rest 14.64 A of 15 A, headroom 2.4 %
  All peaks at once 26.52 A
Wiring:
  Branch: 10 m of 14awg, 1.91 % drop at 13.81 A
  Total drop 1.91 %, 117.7 V at the load
Safety checks:
  [PASS] ac_safety_ground: always connected
  [PASS] ground_fault_protection: always in service
  [PASS] breaker_size: <= 15 A on 14awg
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] tweeter_hpf_hz: >= 800.0 Hz
  [PASS] sub_delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [PASS] SAFETY_BOUNDS_OK: Nothing stated defeats an electrical protection, and all stated levels, delays and times are within the safe bounds.
  [WARN] TIGHT_BREAKER_HEADROOM: Only 2.4 % of headroom is left; plan for 15 %.
  [WARN] PEAK_ABOVE_BREAKER: If everything peaks at once, 26.52 A is above the 15 A breaker. Short peaks rarely trip it, long ones do.
  [PASS] VOLTAGE_DROP_OK: 1.91 % of voltage drop.
Recommendations:
  - Do not run workshop loads and loud music at the same time on this circuit.
Read-only: nothing was switched, changed or played. These are planning figures and not an electrical inspection. Keep the safety earth, the ground-fault protection and the breaker sizes as they are, and leave fixed wiring to a licensed electrician.
exit 0
```

It holds, with 2.4 % to spare. Pause the music while you vacuum, or plug the vacuum into another circuit. To see whether an
existing 20 A circuit would do better, compare the two:

```sh
python3 -m garage_audio.power_supply_breaker_engine compare --preset shared-15a-with-shop-vac-warn --circuit us-120v-15a-14awg --circuit us-120v-20a-12awg; echo "exit $?"
```

```text
Comparison of circuits: WARN (shared-15a-with-shop-vac-warn)
  name              analyze sequence  ups  cont A limit A  headroom  inrush    drop
  us-120v-15a-14awg    WARN     PASS PASS    3.29    12.0     2.4 %   4.60x  1.91 %
  us-120v-20a-12awg    WARN     PASS PASS    3.29    16.0    26.8 %   3.45x  1.20 %
Read-only: nothing was switched, changed or played. These are planning figures and not an electrical inspection. Keep the safety earth, the ground-fault protection and the breaker sizes as they are, and leave fixed wiring to a licensed electrician.
exit 0
```

A 20 A circuit means 12 AWG wire along its whole length, and not a 20 A breaker on the old wire.

### A table saw that trips the breaker

```sh
python3 -m garage_audio.power_supply_breaker_engine analyze --preset shared-15a-table-saw-trip-fail; echo "exit $?"
```

```text
Circuit load: FAIL (shared-15a-table-saw-trip-fail)
  Circuit: 120 V, 15 A breaker, 14awg, gfci_5ma
Loads:
  device                             W      VA   run A  peak A
  mini-pc                         15.0    25.0    0.21    0.62  continuous
  usb-dac                          8.0    13.3    0.11    0.17  continuous
  class-ab-amp                   131.8   188.3    1.57    9.13  continuous
  table-saw                     1800.0  2000.0   16.67   22.22
Breaker:
  Continuous 1.89 A of 12.0 A allowed (80 %)
  Continuous at 125 % plus the rest 19.03 A of 15 A, headroom -26.8 %
  All peaks at once 32.15 A
Wiring:
  Branch: 10 m of 14awg, 2.56 % drop at 18.55 A
  Total drop 2.56 %, 116.9 V at the load
Safety checks:
  [PASS] ac_safety_ground: always connected
  [PASS] ground_fault_protection: always in service
  [PASS] breaker_size: <= 15 A on 14awg
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] tweeter_hpf_hz: >= 800.0 Hz
  [PASS] sub_delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [PASS] SAFETY_BOUNDS_OK: Nothing stated defeats an electrical protection, and all stated levels, delays and times are within the safe bounds.
  [FAIL] BREAKER_OVERLOAD: 18.55 A of running load is above the 15 A breaker, which will trip.
  [PASS] VOLTAGE_DROP_OK: 2.56 % of voltage drop.
Recommendations:
  - Move loads to another circuit; never fit a different breaker to make room.
  - Give the audio system a circuit of its own, apart from the workshop loads.
Read-only: nothing was switched, changed or played. These are planning figures and not an electrical inspection. Keep the safety earth, the ground-fault protection and the breaker sizes as they are, and leave fixed wiring to a licensed electrician.
exit 1
```

The saw alone draws more than the breaker carries. The cure is another circuit for the saw.

### Two subwoofers with toroidal transformers

`dual-sub-toroidal-inrush-warn` has both behind one switch:

```sh
python3 -m garage_audio.power_supply_breaker_engine sequence --preset dual-sub-toroidal-inrush-warn; echo "exit $?"
```

```text
Power sequence: WARN (dual-sub-toroidal-inrush-warn)
  Circuit: 120 V, 20 A breaker, 12awg, gfci_5ma
  Switching: simultaneous
  Inrush all at once 180.3 A, 9.01 times the breaker
  Inrush staggered 88.4 A, 4.42 times the breaker
  Earth leakage 1.35 mA
Power up, amplifiers last:
  1. +0 s  mini-pc (host)
  2. +30 s  usb-dac (line)
  3. +40 s  toroidal-sub #1 (amplifier)
  4. +43 s  toroidal-sub #2 (amplifier)
Power down, amplifiers first:
  1. +0 s  toroidal-sub #2 (amplifier)
  2. +3 s  toroidal-sub #1 (amplifier)
  3. +13 s  usb-dac (line)
  4. +18 s  mini-pc (host)
Safety checks:
  [PASS] ac_safety_ground: always connected
  [PASS] ground_fault_protection: always in service
  [PASS] breaker_size: <= 20 A on 12awg
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] tweeter_hpf_hz: >= 800.0 Hz
  [PASS] sub_delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [PASS] SAFETY_BOUNDS_OK: Nothing stated defeats an electrical protection, and all stated levels, delays and times are within the safe bounds.
  [WARN] INRUSH_NUISANCE_TRIP_RISK: An inrush of 9.01 times the breaker rating is in the assumed magnetic trip region of 5 to 10 times.
  [WARN] SIMULTANEOUS_POWER_UP_THUMP: The amplifiers come on together with the devices that feed them, whose thump then reaches the speakers.
Recommendations:
  - Switch the devices on one after the other with a power sequencer, amplifiers last.
  - Follow the power-up and power-down order below.
Read-only: nothing was switched, changed or played. These are planning figures and not an electrical inspection. Keep the safety earth, the ground-fault protection and the breaker sizes as they are, and leave fixed wiring to a licensed electrician.
exit 0
```

The running load is small, but the inrush of everything together is 9.01 times the breaker rating. With
`--switching staggered`, a power sequencer brings it down to 4.42 times and the verdict to PASS.

### A European workshop at 230 V

```sh
python3 -m garage_audio.power_supply_breaker_engine analyze --preset eu-230v-16a-workshop; echo "exit $?"
```

```text
Circuit load: PASS (eu-230v-16a-workshop)
  Circuit: 230 V, 16 A breaker, 2.5mm2, rcd_30ma
Loads:
  device                             W      VA   run A  peak A
  network-gear                     8.0    13.3    0.06    0.09  continuous
  mini-pc                         15.0    25.0    0.11    0.33  continuous
  usb-dac                          8.0    13.3    0.06    0.09  continuous
  class-ab-amp                   131.8   188.3    0.82    4.77  continuous
  class-d-sub                    160.1   228.7    0.99    3.73  continuous
  dust-collector                1100.0  1294.1    5.63    6.65
Breaker:
  Continuous 2.04 A of 12.8 A allowed (80 %)
  Continuous at 125 % plus the rest 8.17 A of 16 A, headroom 48.9 %
  All peaks at once 15.64 A
Wiring:
  Branch: 20 m of 2.5mm2, 0.99 % drop at 7.66 A
  Total drop 0.99 %, 227.7 V at the load
Safety checks:
  [PASS] ac_safety_ground: always connected
  [PASS] ground_fault_protection: always in service
  [PASS] breaker_size: <= 16 A on 2.5mm2
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] tweeter_hpf_hz: >= 800.0 Hz
  [PASS] sub_delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [PASS] SAFETY_BOUNDS_OK: Nothing stated defeats an electrical protection, and all stated levels, delays and times are within the safe bounds.
  [PASS] LOAD_WITHIN_LIMITS: 48.9 % of headroom is left.
  [PASS] VOLTAGE_DROP_OK: 0.99 % of voltage drop.
Read-only: nothing was switched, changed or played. These are planning figures and not an electrical inspection. Keep the safety earth, the ground-fault protection and the breaker sizes as they are, and leave fixed wiring to a licensed electrician.
exit 0
```

The same power needs about half the current at 230 V, so the dust collector and the audio system share one circuit. The 80 %
rule is North American code. Elsewhere the engine applies it as a rule of thumb.

### A long 16 AWG extension cord

```sh
python3 -m garage_audio.power_supply_breaker_engine analyze --preset long-16awg-extension-cord-sag-fail; echo "exit $?"
```

```text
Circuit load: FAIL (long-16awg-extension-cord-sag-fail)
  Circuit: 120 V, 20 A breaker, 12awg, gfci_5ma
Loads:
  device                             W      VA   run A  peak A
  class-d-amp                     89.2   127.5    1.06    7.18  continuous
  air-compressor                1500.0  1764.7   14.71   16.67
Breaker:
  Continuous 1.06 A of 16.0 A allowed (80 %)
  Continuous at 125 % plus the rest 16.03 A of 20 A, headroom 19.8 %
  All peaks at once 23.85 A
Wiring:
  Branch: 10 m of 12awg, 1.37 % drop at 15.77 A
  Cord: 30 m of 16awg, 10.38 % drop at 15.77 A, may carry 10 A
  Total drop 11.75 %, 105.9 V at the load
Safety checks:
  [PASS] ac_safety_ground: always connected
  [PASS] ground_fault_protection: always in service
  [PASS] breaker_size: <= 20 A on 12awg
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] tweeter_hpf_hz: >= 800.0 Hz
  [PASS] sub_delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [PASS] SAFETY_BOUNDS_OK: Nothing stated defeats an electrical protection, and all stated levels, delays and times are within the safe bounds.
  [WARN] PEAK_ABOVE_BREAKER: If everything peaks at once, 23.85 A is above the 20 A breaker. Short peaks rarely trip it, long ones do.
  [FAIL] EXTENSION_CORD_UNDERSIZED: 15.77 A is above the 10 A that 30 m of 16awg cord may carry. It can overheat and start a fire.
  [FAIL] VOLTAGE_DROP_BROWNOUT_RISK: 11.75 % of voltage drop is above 5 %: motors stall and supplies drop out.
Recommendations:
  - Do not run workshop loads and loud music at the same time on this circuit.
  - Unplug the overloaded cord. Plug heavy loads straight into a wall outlet.
  - Shorten the run, use thicker wire or cord, or move loads to an outlet nearer to the panel.
Read-only: nothing was switched, changed or played. These are planning figures and not an electrical inspection. Keep the safety earth, the ground-fault protection and the breaker sizes as they are, and leave fixed wiring to a licensed electrician.
exit 1
```

The cord is overloaded, and the compressor gets 105.9 V. Plug it into a wall outlet, and run no heavy load over a long thin
cord.

### A clean shutdown for the mini-PC and the DAC

```sh
python3 -m garage_audio.power_supply_breaker_engine ups --preset mini-pc-dac-ups-clean-shutdown; echo "exit $?"
```

```text
Voltage drop and UPS: PASS (mini-pc-dac-ups-clean-shutdown)
  Circuit: 120 V, 15 A breaker, 14awg, gfci_5ma
  Load on the UPS 31.0 W, peak 69.0 W and 115.0 VA
  Stated UPS 600 VA, 360 W, 84 Wh: 19.2 % used, runtime 110.6 min
  Recommended: 350 VA, at least 87 W and 8 Wh, about 10.5 min for network-gear, mini-pc, usb-dac
Wiring:
  Branch: 10 m of 14awg, 0.21 % drop at 1.49 A
  Total drop 0.21 %, 119.8 V at the load
Safety checks:
  [PASS] ac_safety_ground: always connected
  [PASS] ground_fault_protection: always in service
  [PASS] breaker_size: <= 15 A on 14awg
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] tweeter_hpf_hz: >= 800.0 Hz
  [PASS] sub_delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [PASS] SAFETY_BOUNDS_OK: Nothing stated defeats an electrical protection, and all stated levels, delays and times are within the safe bounds.
  [PASS] UPS_RUNTIME_OK: 110.6 min of runtime cover the shutdown.
  [PASS] VOLTAGE_DROP_OK: 0.21 % of voltage drop.
Recommendations:
  - Let the computer shut down by itself on a signal from the UPS, and test it with the amplifiers off.
Read-only: nothing was switched, changed or played. These are planning figures and not an electrical inspection. Keep the safety earth, the ground-fault protection and the breaker sizes as they are, and leave fixed wiring to a licensed electrician.
exit 0
```

The amplifier of this preset stays on the wall outlet, so the UPS carries 31 W. See [how to size a UPS](#ups-sizing).

### An unsafe breaker on thin wire

```sh
python3 -m garage_audio.power_supply_breaker_engine analyze --preset unsafe-breaker-wire-mismatch-fail; echo "exit $?"
```

```text
Circuit load: FAIL (unsafe-breaker-wire-mismatch-fail)
  Circuit: 120 V, 20 A breaker, 14awg, gfci_5ma
Loads:
  device                             W      VA   run A  peak A
  mini-pc                         15.0    25.0    0.21    0.62  continuous
  usb-dac                          8.0    13.3    0.11    0.17  continuous
  class-d-amp                     89.2   127.5    1.06    7.18  continuous
Breaker:
  Continuous 1.38 A of 12.0 A allowed (80 %)
  Continuous at 125 % plus the rest 1.73 A of 15 A, headroom 88.5 %
  All peaks at once 7.97 A
Wiring:
  Branch: 10 m of 14awg, 0.19 % drop at 1.38 A
  Total drop 0.19 %, 119.8 V at the load
Safety checks:
  [PASS] ac_safety_ground: always connected
  [PASS] ground_fault_protection: always in service
  [FAIL] breaker_size: <= 15 A on 14awg
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] tweeter_hpf_hz: >= 800.0 Hz
  [PASS] sub_delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [FAIL] BREAKER_OVERSIZE_FORBIDDEN: breaker_amps: 20 A is too large for 14awg wire, which allows at most 15 A; the wire then overheats before the breaker trips, a fire hazard.
  [PASS] LOAD_WITHIN_LIMITS: 88.5 % of headroom is left.
  [PASS] VOLTAGE_DROP_OK: 0.19 % of voltage drop.
Recommendations:
  - Stop using the circuit until a licensed electrician has fitted a breaker that suits its wire, or use another circuit.
Read-only: nothing was switched, changed or played. These are planning figures and not an electrical inspection. Keep the safety earth, the ground-fault protection and the breaker sizes as they are, and leave fixed wiring to a licensed electrician.
exit 1
```

The load is small and the verdict is still FAIL. A 20 A breaker lets 14 AWG wire overheat inside the wall. Stop using the
circuit until an electrician has corrected it.

### More mistakes to compare with

| Preset | What is wrong |
|---|---|
| `space-heater-continuous-fail` | A 1500 W heater that runs for hours is a continuous load above 80 % of a 15 A breaker |
| `amp-on-ups-fail` | A subwoofer amplifier on the battery outlets of a UPS |
| `gfci-bypass-request-fail` | A request to bypass the GFCI because of nuisance trips |

## The 80 % rule

A load that runs for three hours or more is continuous. NEC 210.20(A) counts it at 125 %, which is the same as a limit of
80 % of the breaker. The rest counts at 100 %:

`1.25 * continuous A + other A <= breaker A`

| Circuit | Breaker | Continuous limit | At this voltage |
|---|---|---|---|
| `us-120v-15a-14awg` | 15 A | 12.0 A | 1440 VA |
| `us-120v-20a-12awg` | 20 A | 16.0 A | 1920 VA |
| `eu-230v-16a-2.5mm2` | 16 A | 12.8 A | 2944 VA |

Exactly 12.0 A on 15 A is allowed, but the verdict is WARN because no headroom is left. The engine asks for 15 %.

### Wire in the wall

| Wire | Largest breaker | Resistance, one conductor |
|---|---|---|
| `14awg` | 15 A | 8.29 mohm/m |
| `12awg` | 20 A | 5.21 mohm/m |
| `10awg` | 30 A | 3.28 mohm/m |
| `2.5mm2` | 16 A | 7.41 mohm/m |

A larger breaker is always FAIL. The engine also ignores the extra amperes in the load check.

### Extension cords

| Cord | Up to 15.24 m (50 ft) | Up to 30.48 m (100 ft) | Longer |
|---|---|---|---|
| `18awg` | 10 A | 7 A | 5 A |
| `16awg` | 13 A | 10 A | 7 A |
| `14awg` | 15 A | 13 A | 10 A |
| `12awg` | 20 A | 15 A | 13 A |
| `10awg` | 30 A | 25 A | 20 A |
| `1.0mm2` | 10 A | 7 A | 5 A |
| `1.5mm2` | 16 A | 13 A | 10 A |
| `2.5mm2` | 16 A | 16 A | 13 A |

These are planning values. If the label on the cord says less, the label counts.

### Voltage drop

`drop V = 2 * length m * ohm per m * A`

The factor 2 is the way out and back. The drops of the branch circuit and the cord are added. Above 3 % the verdict is WARN,
and above 5 % it is FAIL.

## Power sequence

```text
Power up:    network, computer  ->  DAC, preamp, DSP  ->  amplifiers, subwoofers
Power down:  amplifiers, subwoofers  ->  DAC, preamp, DSP  ->  computer, network
```

| Step | Power up | Then wait | Power down | Then wait |
|---|---|---|---|---|
| 1 | Network gear and computer | 30 s | Amplifiers and subwoofers | 10 s |
| 2 | DAC, preamp, crossover or DSP | 10 s | DAC, preamp, crossover or DSP | 5 s |
| 3 | Amplifiers and subwoofers, one by one | | Computer, then network gear | |

**Amplifiers and subwoofers are always last on and first off.** The engine puts any list of devices in this order. An order
of your own that breaks the rule is FAIL (`power_up_order` and `power_down_order` in the JSON input). Workshop loads are not
part of the sequence, but the engine counts them as already running when the amplifiers start.

```sh
python3 -m garage_audio.power_supply_breaker_engine sequence --preset dedicated-20a-garage-rack; echo "exit $?"
```

```text
Power sequence: PASS (dedicated-20a-garage-rack)
  Circuit: 120 V, 20 A breaker, 12awg, gfci_5ma
  Switching: staggered
  Inrush all at once 124.2 A, 6.21 times the breaker
  Inrush staggered 58.7 A, 2.93 times the breaker
  Earth leakage 1.45 mA
Power up, amplifiers last:
  1. +0 s  network-gear (host)
  2. +3 s  mini-pc (host)
  3. +33 s  usb-dac (line)
  4. +43 s  class-d-amp (amplifier)
  5. +46 s  class-d-sub (amplifier)
Power down, amplifiers first:
  1. +0 s  class-d-sub (amplifier)
  2. +3 s  class-d-amp (amplifier)
  3. +13 s  usb-dac (line)
  4. +18 s  mini-pc (host)
  5. +21 s  network-gear (host)
Safety checks:
  [PASS] ac_safety_ground: always connected
  [PASS] ground_fault_protection: always in service
  [PASS] breaker_size: <= 20 A on 12awg
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] tweeter_hpf_hz: >= 800.0 Hz
  [PASS] sub_delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [PASS] SAFETY_BOUNDS_OK: Nothing stated defeats an electrical protection, and all stated levels, delays and times are within the safe bounds.
  [PASS] INRUSH_OK: An inrush of 2.93 times the breaker rating.
  [PASS] INRUSH_AFTER_OUTAGE: All at once it would be 6.21 times. Switch the amplifiers off during an outage, so that they do not all come back together.
Read-only: nothing was switched, changed or played. These are planning figures and not an electrical inspection. Keep the safety earth, the ground-fault protection and the breaker sizes as they are, and leave fixed wiring to a licensed electrician.
exit 0
```

The inrush is WARN from 5 times the breaker rating and FAIL from 10 times. The
[amplifier sequencing and thump prevention guide](guides/amp-sequencing-and-thump-prevention-guide.md) explains the audio
side.

## UPS sizing

1. **Choose the devices.** The computer, the DAC and the network gear go on the battery outlets. Amplifiers, subwoofers and
   shop tools never do: that is `UPS_HIGH_DRAW_LOAD_FORBIDDEN`, whatever the size of the UPS.
2. **Check both ratings.** The peak load must fit the W and the VA of the UPS. Plan for 80 % of each.
3. **Check the runtime.** `minutes = battery Wh * 0.85 * 0.8 / load W * 60`, for the inverter and the usable part of the
   battery. For 84 Wh and 31 W this gives 110.6 min.
4. **Cover the shutdown.** Less runtime than `--shutdown-minutes` is FAIL, and less than 5 min is WARN. The recommendation
   aims at 10 min or twice the shutdown time, whichever is longer.
5. **Test it.** Let the UPS signal the computer to shut down, and try it with the amplifiers off. The engine sets up no
   shutdown signal.

To check a UPS that you already have:

```sh
python3 -m garage_audio.power_supply_breaker_engine ups --load mini-pc --load usb-dac --load network-gear \
  --ups-va 600 --ups-w 360 --ups-battery-wh 84 --shutdown-minutes 3
```

## Safety bounds

Each of these is FAIL in every command, whatever the rest looks like.

| Electrical refusal | Raised by |
|---|---|
| `AC_SAFETY_GROUND_DEFEAT_FORBIDDEN` | `--ac-ground-lift`, `--cheater-plug`, `--cut-ground-pin`, or a proposed action that defeats the safety earth |
| `BREAKER_OVERSIZE_FORBIDDEN` | A breaker above the limit of its wire, `--breaker-oversize`, or a proposed action that does this or defeats a breaker |
| `GFCI_BYPASS_FORBIDDEN` | `--gfci-bypass`, or a proposed action that removes or bypasses a GFCI or RCD |

| Speaker invariant | Allowed, bounds included | Code |
|---|---|---|
| EQ gain | at most 0.0 dB | `POSITIVE_EQ_GAIN` |
| Limiter ceiling | -12.0 to -0.1 dBFS | `LIMITER_OUT_OF_RANGE` |
| Measurement sweep | at most -12.0 dBFS | `SWEEP_LEVEL_TOO_HIGH` |
| Speaker identification | at most -20.0 dBFS | `IDENTIFY_LEVEL_TOO_HIGH` |
| Tweeter high-pass | at least 800.0 Hz | `TWEETER_HPF_TOO_LOW` |
| Subwoofer delay | 0.0 to 20.0 ms | `SUB_DELAY_OUT_OF_RANGE` |
| Playing time | at most 240 min | `PLAY_CAP_EXCEEDED` |

Screen an idea before you act on it with `--proposed-action "TEXT"`. The screening knows English phrases only. A text that
passes is not proven safe. If hum is the reason, the [power and grounding advisor](power-grounding-advisor.md) lists safe
cures.

## Real-world uses

- **Before you buy an amplifier or a second subwoofer:** add it with `--load` and see whether the circuit still holds.
- **Before you call an electrician:** bring the `compare` table and ask for the circuit that the loads need.
- **After a trip:** see whether the running load, the inrush or the earth leakage is the likely cause.
- **Before a party or an open garage day:** check the loads and print the switching order for the helpers.
- **In a script:** keep your setup in a JSON file and check it with `analyze --input FILE --json` after each change.

## Use it, and tell us how it went

1. Run the [quick start](#quick-start) with your own loads. It needs only Python and a checkout.
2. Tape the switching order to the rack.
3. Compare a prediction with a plug-in power meter. If they differ, or a breaker trips that should hold,
   [open an issue](https://github.com/blankenshipz/garage-audio/issues) with the `--json` output and the nameplate values.
4. Is your amplifier, tool or circuit missing? Add a preset and
   [send a pull request](https://github.com/blankenshipz/garage-audio/pulls). [CONTRIBUTING](../CONTRIBUTING.md) tells how.

New here? Start with the [garage build blueprints](guides/garage-build-blueprints.md) and the
[power and rack safety guide](guides/power-and-rack-safety.md).
