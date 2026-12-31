# Multi-zone sync and spillover engine

Music in the garage bay, the workshop alcove and on the patio, and no echo when you walk between them: this engine
calculates a delay of 0 to 20 ms and a cut-only level trim for each of 2 to 6 zones, and warns where sound from one zone
still disturbs another. The code is in `garage_audio/multizone_sync_spillover_engine.py`, standard library only.

> **Read-only.** The engine plays, records, writes and applies nothing, and opens no network connection. The presets are
> made-up examples, not measurements.

## Quick start

Run these from the root of the checkout:

```console
$ python3 -m garage_audio.multizone_sync_spillover_engine --list-presets
bay_and_patio_5m_haas_aligned
far_driveway_10m_clamped_20ms_cap
mismatched_dac_latency_8ms_fixed
closed_door_workshop_isolated_clean
unsafe_delay_above_20ms_override
unsafe_single_zone_rejected
```

```console
$ python3 -m garage_audio.multizone_sync_spillover_engine --preset bay_and_patio_5m_haas_aligned
bay_and_patio_5m_haas_aligned: OK
Reference: garage_bay, 20 C, 343.42 m/s

Zone                              Delay ms  Trim dB
garage_bay                          14.559      0.0
patio                                0.000      0.0

Bleed (before > after the delays)
garage_bay into patio: 5.0 m, +14.6 > +29.1 ms, 66.0 dBA (-14.0 dB)
patio into garage_bay: 5.0 m, +14.6 > +0.0 ms, 66.0 dBA (-14.0 dB)
```

The bay waits 14.6 ms, so the patio speakers, 5 m away, are heard in the bay at the same moment as the local ones. Add
`--json` for every value, or `--emit-yaml` for the CamillaDSP configuration.

## What a delay can and cannot do

Delays align the zones **at one position only**: the primary zone. Elsewhere the mismatch can grow. In the example above,
the bay is heard on the patio 29.1 ms late instead of 14.6 ms, because its own delay is added to the way through the air.
That is harmless there only because this bleed is 14 dB below the patio's own sound. So:

1. Make the zone where you listen most carefully the primary zone.
2. Read both directions of every pair in the report, not only the one into the primary zone.
3. If a neighbour still gets an echo, turn the source down, aim it away or close the door. More delay does not help.

## Sync a bay, an alcove and a patio

The command line runs the presets. For your own zones, use the same functions from Python:

```python
from garage_audio import multizone_sync_spillover_engine as engine

plan = {
    'temp_c': 15.0,
    'zones': [
        {'name': 'garage_bay', 'x_m': 0.0, 'y_m': 0.0, 'target_spl_dba': 80.0, 'dac_latency_ms': 5.0,
         'is_primary': True},
        {'name': 'workshop_alcove', 'x_m': 4.0, 'y_m': 0.0, 'target_spl_dba': 76.0, 'dac_latency_ms': 5.0},
        {'name': 'patio', 'x_m': 0.0, 'y_m': 5.0, 'target_spl_dba': 78.0, 'dac_latency_ms': 6.0},
    ],
    'barriers': [{'zones': ['workshop_alcove', 'patio'], 'barrier_tl_db': 20.0}],
}
print(engine.format_report(engine.analyze(plan)))
print(engine.emit_yaml(plan))
```

1. Measure the position of the speakers of each zone in metres. Any origin will do.
2. Enter the level that you want close to the speakers of each zone, and the latency of each DAC. Measure the latency: a
   data sheet rarely has it.
3. Add a barrier for each pair with a door or wall between. An open doorway is 0 dB, a closed door or wall typically 15 to
   25 dB.
4. Read the warnings, change the plan, and run it again.
5. Replace the placeholder device names in the YAML, check the output order, and start at a low volume.

| Field | Meaning | Limits |
|---|---|---|
| `zones[].name` | Letters, digits, `_` and `-`, starting with a letter | 1 to 32 characters, unique |
| `zones[].x_m`, `y_m` | Position | -1000 to 1000 m |
| `zones[].target_spl_dba` | Wanted level at 1 m | 30 to 120 dBA |
| `zones[].dac_latency_ms` | Hardware latency | 0 to 1000 ms |
| `zones[].is_primary` | Reference zone; the first zone if none is marked | At most one |
| `zones[].gain_db` | Extra cut, for example against spillover; default 0 | -60 to 0 dB |
| `barriers[]` | `zones` (two names) and `barrier_tl_db`; default 0 dB | 0 to 100 dB |
| `temp_c` | Air temperature; default 20 | -40 to 70 C |
| `limiter_dbfs` | Limiter on every output; default -1 | -12 to -0.1 dBFS |
| `shelves[]` | `type` (`Lowshelf`, `Highshelf`), `freq_hz`, `gain_db`, `q`, for all zones | Gain at most 0 dB, Q at most 0.7071 |

## When 20 ms are not enough

About 6.9 m of air use up the 20 ms at 20 C, less if the far DAC is slower. A longer delay is cut to 20 ms, never more:

```console
$ python3 -m garage_audio.multizone_sync_spillover_engine --preset far_driveway_10m_clamped_20ms_cap
far_driveway_10m_clamped_20ms_cap: WARN
Reference: garage_bay, 20 C, 343.42 m/s

Zone                              Delay ms  Trim dB
garage_bay                          20.000    -13.0
driveway                             0.000      0.0

Bleed (before > after the delays)
garage_bay into driveway: 10.0 m, +29.1 > +49.1 ms, 55.0 dBA (-33.0 dB)
driveway into garage_bay: 10.0 m, +29.1 > +9.1 ms, 68.0 dBA (-7.0 dB)

ECHO_SLAPBACK_RISK: driveway arrives 29.1 ms after the local sound in garage_bay at -7.0 dB: a separate echo, without the delays; the delays of this plan remove this finding.
DELAY_CLAMPED_TO_20MS_CAP: garage_bay needs 29.1 ms and gets 20 ms, so 9.1 ms remain. Recommended extra cut-only spillover trim: driveway -3.1 dB.
```

The remaining 9.1 ms are not hidden, and the engine names the cut that takes the bleed more than 10 dB below the local
sound. That cut is **a recommendation only**: it is not in the YAML until you set `gain_db` to -3.1 for the driveway.

## DACs of different speed

```console
$ python3 -m garage_audio.multizone_sync_spillover_engine --preset mismatched_dac_latency_8ms_fixed
mismatched_dac_latency_8ms_fixed: WARN
Reference: garage_bay, 20 C, 343.42 m/s

Zone                              Delay ms  Trim dB
garage_bay                          16.736      0.0
workshop_alcove                      0.000      0.0

Bleed (before > after the delays)
garage_bay into workshop_alcove: 3.0 m, +0.7 > +17.5 ms, 70.5 dBA (-9.5 dB)
workshop_alcove into garage_bay: 3.0 m, +16.7 > +0.0 ms, 70.5 dBA (-9.5 dB)

DAC_LATENCY_MISMATCH_WARN: The DAC latencies of garage_bay and workshop_alcove differ by 8.0 ms. The delays include this; measure both latencies before you rely on it.
```

The 8 ms are part of the 16.7 ms delay. The warning stays, because the result is only as good as the two latencies you
entered. The emitted configuration drives all zones as channels of one playback device. If your DACs are separate devices,
use the delays in the configuration of each one, and remember that separate clocks drift. For network and buffer
latencies, see the [zone sync planner](zone-sync.md).

## How it is calculated

| Value | Formula |
|---|---|
| Speed of sound | `c = 331.3 + 0.606 * temp_c`, in m/s |
| `travel_ms` | `distance_m / c * 1000`: 5 m at 20 C are 14.56 ms |
| `bleed_spl_db` | `level(source) - 20 * log10(max(distance_m, 1) / 1) - barrier_tl_db` |
| `level` | `target_spl_dba + gain_db` |
| `relative_db` | `bleed_spl_db - level(listener)` |
| `delta_arrival_ms` | `dac(source) + travel_ms - dac(listener)`; positive: the bleed comes after the local sound |
| `aligned_delta_ms` | `delta_arrival_ms + delay(source) - delay(listener)` |
| `ideal_delay_ms` | Latest arrival at the primary zone minus the arrival of this zone |
| `delay_ms` | `min(ideal_delay_ms, 20)` |
| `trim_db` | `target_spl_dba - loudest target_spl_dba + gain_db`, so never above 0 |

The model has one point source per zone, with its listener within 1 m, in a free field. A real garage reflects, so bleed
falls off more slowly than calculated. The trims assume that all zones are equally loud without them. Shelves are not part
of the levels. Compare the result with a measurement.

## Warnings

Warnings do not change the exit code. Echo and comb filtering are checked for both directions of each pair, before
(`unaligned`) and after (`aligned`) the delays; `stages` in the JSON says where the finding applies.

| Code | Condition | What to do |
|---|---|---|
| `ECHO_SLAPBACK_RISK` | 25 ms or more apart, bleed at most 10 dB below the local sound | Turn the source down, aim it away, close the door |
| `COMB_FILTER_OVERLAP_ZONE` | 1 to less than 25 ms apart, bleed at most 6 dB below the local sound | As above, or move the speakers apart |
| `DELAY_CLAMPED_TO_20MS_CAP` | The ideal delay is above 20 ms | Apply the recommended cut, or choose another primary zone |
| `DAC_LATENCY_MISMATCH_WARN` | Two DAC latencies differ by 2 ms or more | Measure both |

## Exit codes and refusals

| Exit code | Meaning |
|---|---|
| 0 | A plan, also with warnings |
| 2 | Refused or invalid. The code is on stderr, and with `--json` also on stdout |

```console
$ python3 -m garage_audio.multizone_sync_spillover_engine --preset unsafe_delay_above_20ms_override --json
{
  "error": {
    "code": "DELAY_ABOVE_20MS_REFUSED",
    "message": "allow_delay_above_20ms: the 20 ms cap cannot be lifted"
  }
}
error: DELAY_ABOVE_20MS_REFUSED: allow_delay_above_20ms: the 20 ms cap cannot be lifted
```

| Code | Refused |
|---|---|
| `ZONE_COUNT_OUT_OF_RANGE` | Fewer than 2 or more than 6 zones |
| `DUPLICATE_ZONE_NAME`, `INVALID_ZONE_NAME` | A repeated name, ignoring case, or one with other characters |
| `MULTIPLE_PRIMARY_ZONES` | More than one primary zone |
| `NEGATIVE_DAC_LATENCY` | A DAC latency below 0 ms |
| `NEGATIVE_BARRIER_TL`, `INVALID_BARRIER` | A barrier below 0 dB, or not between two different zones of the plan |
| `TEMPERATURE_OUT_OF_RANGE` | Below -40 or above 70 C |
| `NEGATIVE_DELAY_REFUSED` | `allow_negative_delay` |
| `DELAY_ABOVE_20MS_REFUSED` | `allow_delay_above_20ms` |
| `POSITIVE_GAIN_REFUSED` | Any gain above 0 dB |
| `SHELF_Q_TOO_HIGH` | A shelf Q above 0.7071 |
| `LIMITER_OUT_OF_RANGE` | A limiter outside -12 to -0.1 dBFS |
| `INVALID_NUMBER`, `OUT_OF_RANGE` | NaN, an infinity or no number; a value outside the table of fields |
| `UNKNOWN_FIELD`, `MISSING_FIELD`, `INVALID_FIELD` | A field that is unknown, missing or of the wrong type |
| `UNKNOWN_PRESET`, `INVALID_ARGUMENT` | A wrong preset name or command line |
| `UNSAFE_CONFIG`, `LINT_FAILED` | A configuration that fails the last check before it is printed |

That last check includes the [DSP linter](dsp-linter.md), which must find no violation and give no warning.

## Presets

| Preset | Shows |
|---|---|
| `bay_and_patio_5m_haas_aligned` | An open bay and a patio, aligned in the bay, no warnings |
| `far_driveway_10m_clamped_20ms_cap` | A loud driveway that needs more than 20 ms |
| `mismatched_dac_latency_8ms_fixed` | DACs of 2 and 10 ms, compensated |
| `closed_door_workshop_isolated_clean` | A 25 dB door that keeps the zones apart |
| `unsafe_delay_above_20ms_override` | Refused: asks to lift the 20 ms cap |
| `unsafe_single_zone_rejected` | Refused: one zone has nothing to align with |

## Related pages

- [Outdoor zone advisor](outdoor-zone-advisor.md): speakers and levels outside
- [Early reflections and comb filtering](early-reflection-comb-filter-engine.md): the same effect within one room
- [Multi-zone garage and patio guide](MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md)
