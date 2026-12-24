# UMIK-1 checklist before a measurement

For a UMIK-1, a UMIK-2 or another USB microphone with calibration files for its own serial number. Background and agent prompts:
[DAC and microphone compatibility](../../docs/guides/dac-and-mic-compatibility.md#measurement-microphones).

> Measuring is tested with a simulated room, not yet on real hardware. The input limits below are rules of thumb. The two
> playback ceilings are fixed.

## 1. Calibration file and orientation

- [ ] The serial number of the files is the one printed on this microphone. No check can tell you this.
- [ ] Both files, 0° and 90°, are installed.
- [ ] The microphone points the way the file expects:

  | File | Point the microphone | Typical use |
  |---|---|---|
  | **90°** (the default here) | Straight up at the ceiling | The whole room, several speakers |
  | **0°** | At the speakers | One speaker on its axis |

- [ ] `measure_calibration_status` shows an active calibration for this orientation. Without one, `measure_level_check` and
  `measure_sweep` refuse a `usb_calibrated` microphone with `calibration_required`.
- [ ] The file passes the audit. Ask an agent to run `mic_calibration_audit` with the text of the file, or run:

  ```sh
  garage-audio mic-check calibration --file mic-90deg.txt --expected-orientation 90deg
  ```

  For the 0° file, use `--expected-orientation 0deg`.

## 2. Placement

- [ ] The microphone is on a stand at ear height at the seat, not in a hand.
- [ ] A USB extension cable lets the computer stay where it is.

## 3. Noise floor

- [ ] Compressor, heater and fans are off, and the garage door is closed.
- [ ] `measure_noise_check` says `ok`. It records about 3 seconds and plays nothing, but needs `allow_write` and `allow_measure`.
  `suspiciously_silent` often means the wrong input or a muted microphone.
- [ ] After the first sweep, the signal-to-noise ratio is **at least 25 dB**. Below 25 dB is a warning, below 15 dB a failure.

## 4. Input level

- [ ] The highest level at the microphone input is in the good range:

  | Peak at the input | Result | What to do |
  |---|---|---|
  | -0.5 dBFS or above | Fail: clipped or about to clip | Lower the microphone gain |
  | -3 dBFS or above | Warning | Lower the microphone gain |
  | Below -3 dBFS, down to -35 dBFS | Pass | |
  | Below -35 dBFS | Warning | Raise the microphone gain, or move closer |
  | Below -45 dBFS | Fail | The same |

- [ ] The gain stays the same for the whole session.
- [ ] `measurement.mic.dbfs_at_94db_spl` is `null`, unless somebody has checked it with a calibrator. A level in dB SPL is otherwise
  only an estimate (`nominal_unverified`). Never use it to decide what is safe for your ears.

## 5. Playback level

- [ ] Sweeps are **at or below -12 dBFS**, and identify tones **at or below -20 dBFS**. These are ceilings, not targets.
- [ ] You start quiet: `measure_level_check` first, then `measure_sweep`. **Both make sound.** Tell everybody in the room.
- [ ] For a better signal-to-noise ratio, use a longer sweep or a quieter garage, not a level above the ceiling.

Check the numbers of one sweep, here with example values:

```sh
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
```

## 6. Reflection gate

Only for gated data, for example of one speaker on its axis. The sweep advisor has no command, so run this from the root of the
checkout, with your own distances:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from garage_audio.sweep_advisor import plan_reflection_gate

report = plan_reflection_gate({
    'mic_distance_m': 1, 'speaker_height_m': 1.2, 'mic_height_m': 1.2, 'ceiling_height_m': 2.7,
    'nearest_side_wall_m': 1.5, 'driver_diameter_mm': 165})
print(report['status'], report['first_reflection_surface'], report['t_gate_ms'], 'ms')
print('gated data is valid from', report['f_min_gated_hz'], 'Hz; not covered:', report['uncovered_band_hz'])
EOF
```

```text
pass floor 4.664723 ms
gated data is valid from 214.375 Hz; not covered: None
```

- [ ] **Gated data below `f_min_gated_hz` is not used.** It is invalid.
- [ ] `uncovered_band_hz` is `None`. Otherwise neither the nearfield nor the gated data is valid in that band: move away from the
  surface that reflects first.
- [ ] No car, workbench, garage door, or front or rear wall is nearer. The advisor knows only the floor, the ceiling and one side
  wall.

## Next

[Measurement QA](../../docs/measurement-qa.md) explains every limit, and the [sweep advisor](../../docs/sweep-advisor.md) the
gate. Take three or more sweeps and check them with `garage-audio mic-check session` before you build an EQ.
