# Python SDK cookbook

Call Garage Audio's planners from your own Python code: a room report, a hardware check, a CI gate for a garage build, and a check of
what the neighbors hear. Four scripts that you can run now and copy from, and the pattern for using the same checks in an AI agent or
a home automation.

You need Python 3.13 or newer and a checkout. No audio hardware is needed.

| Script | What it answers | Exit status is not 0 if |
|---|---|---|
| [01_room_audit_report.py](../../examples/python-sdk/01_room_audit_report.py) | What does the room do to the sound, and which cuts help? | The correction has a gain above 0 dB, or the measurement cannot be used |
| [02_hardware_safety_check.py](../../examples/python-sdk/02_hardware_safety_check.py) | Do amplifiers, crossover, limiters and tweeter capacitor fit together? | A plan fails its audit, or an audit accepts a spoiled plan |
| [03_garage_build_validator.py](../../examples/python-sdk/03_garage_build_validator.py) | Are the mounts, stands, isolation and DSP configuration within the limits? | A check fails, or something cannot be checked |
| [04_open_door_neighbor_check.py](../../examples/python-sdk/04_open_door_neighbor_check.py) | How loud is it on the driveway, at the neighbor and at your ear? | An audit or an invariant fails. A level over the limit is only reported |

**Status:** the scripts and every output on this page were run in software, on example values and synthetic data. The results are planning
estimates. They replace neither a measurement nor the data sheet, nor a structural engineer.

## Why plain Python

The planners use the Python standard library only. The scripts here import nothing but that and `garage_audio`, so there is nothing to
install with `pip`.

- **They work offline.** The planners calculate from the numbers you give them. These scripts open no connection and no audio device.
- **They suit a CI safety gate.** A job needs a checkout and Python, and no step that can fail because a package index is down.
- **The same input gives the same result**, so you can compare a plan with the one from last week, and an audit can work it out again.
- **You can read all of it.** Each planner is one module, and its docstring has the formulas.

This is about the planners. The services that play music have dependencies of their own; see the [quickstart](quickstart.md).

## Run the scripts

From the root of the checkout:

```sh
PYTHONPATH=. python3 examples/python-sdk/01_room_audit_report.py
PYTHONPATH=. python3 examples/python-sdk/02_hardware_safety_check.py
PYTHONPATH=. python3 examples/python-sdk/03_garage_build_validator.py
PYTHONPATH=. python3 examples/python-sdk/04_open_door_neighbor_check.py
```

They print a report and write no files. `...` below marks lines that were left out. To use your own values, copy a script and
change the constants at its top. A copy outside `examples/python-sdk/` needs `PYTHONPATH` to name the checkout, and a new `ROOT` for the
example files.

### 1. Room report

Room modes, the nulls from nearby walls, an estimate of the decay with treatments, and cuts that bring the measurement closer to the
`harman-garage` target.

```text
== Room modes ==
Room              6.1 x 6.1 x 2.7 m, 100.5 m3
Modes to 300 Hz   371, the lowest at 28.1 Hz
...
Warning           The length is the same as width: their axial modes pile up at the same frequencies.
...
== Decay (RT60) ==
Estimated RT60    2.36 s in the mid bands (room_estimate)
Target            0.3 to 0.7 s: too_live
...
After treatment   0.52 s (estimate)

== Cut-only correction ==
Measurement       example-2car-garage-raw.json, 241 points
Target            Harman-style garage (harman-garage)
Cut                  55.0 Hz   -8.77 dB  Q 4.98
Cut                 109.9 Hz   -6.29 dB  Q 5.70
Cut                 169.5 Hz   -2.75 dB  Q 7.65
...
== Safety ==
cut_only_verified True
Result            PASS: every gain is at or below 0 dB
```

**What it verifies:** every gain in the plan and in its CamillaDSP filters is at or below 0 dB, `cut_only_verified` is true, and the decay
advice allows no boost. A null is never filled; the report says where to move things instead.

The measurement is [synthetic example data](measurement-walkthrough.md). Give the path of your own to use it, as JSON with `freqs_hz` and
`db`:

```sh
PYTHONPATH=. python3 examples/python-sdk/01_room_audit_report.py my-measurement.json
```

The exit status is 2 if that file cannot be used. The RT60 is estimated from typical bare surfaces, not measured. More:
[room acoustics](../room-acoustics.md), [room decay](../room-decay.md), [target curves](../target-curves.md).

### 2. Hardware check

A 10 inch woofer and a compression driver, each on its own amplifier channel. The script asks for a crossover of 500 Hz, which would
endanger the tweeter:

```text
== Bi-amp crossover ==
Requested         500 Hz
Planned           800 Hz, LR4
Enforced          Tweeter high-pass raised from the requested 500 Hz to the protection floor of 800 Hz.
Trims             {'main': 0.0, 'tweeter': -12.0} dB

== Protection limiters ==
woofer    ceiling -5.99 dBFS (thermal -5.99, peak 0.00), subsonic_hpf 41.3 Hz, applied: False
tweeter   ceiling -10.03 dBFS (thermal -10.03, peak -0.03), tweeter_hpf 800.0 Hz, applied: False

== Passive tweeter protection ==
suitable: 51.0 uF film, rated for 50 V or more, corner 390 Hz, applied: False
...
== Audits of spoiled plans (rejection is expected) ==
crossover, tweeter high-pass moved to 500 Hz: rejected
  * filter tweeter_highpass: the tweeter high-pass is not at or above 800 Hz
crossover, tweeter raised by 3 dB: rejected
  * plan.trims_db.tweeter is a boost; only cuts (0 dB or less) are allowed
limiter, tweeter ceiling raised to 0 dBFS: rejected
  * limiter.clip_limit: 0 dBFS lets more through than the driver takes, which is -7.01 dBFS
capacitor, claims that it was applied: rejected
  * payload.result.applied: must be false; this advisor never changes anything.

== Result ==
Tweeter high-pass 800 Hz, floor 800 Hz
PASS: every plan passed its audit and every spoiled plan was rejected
```

**What it verifies:** each plan passes its audit, the tweeter high-pass is at least 800 Hz in the summary, in the crossover filter and in
the limiter plan, and each spoiled plan is rejected. A rejection is the expected outcome there, so the exit status is still 0.

- **800 Hz is a floor, not a recommendation.** Use the lowest crossover in your driver's data sheet if that is higher.
- **Excursion is not calculated.** The high-pass filters keep the drivers out of the range where they move too far; see the
  [limits of the limiter advisor](../limiter-advisor.md#limitations).

More: [amplifier matching](../amp-matching.md), [crossovers](../crossover-advisor.md),
[passive protection](../passive-crossover-advisor.md).

### 3. Build validator

The template for a CI gate. It checks a wall mount, a speaker stand, the isolation of a subwoofer, what rattles, and a CamillaDSP
configuration:

```text
== Mounts and stands ==
wall_mount     pass   applied: False
  governing safety factor 39.6, minimum 5
stand          warn   applied: False
  * The safety factor against tipping by a push of 45 N is 1.69; at least 2.5 is recommended.
  tip-over safety factor 1.699819, minimum 1.5, tips at 32.0 degrees

== Vibration ==
sub_isolation  pass   applied: False
  natural frequency 11.1 Hz, isolates above 15.8 Hz
...
== DSP configuration ==
dsp_config     pass   applied: False
  structure         pass
  filters           pass
  delays            pass
  cut_only          pass
  limiter           pass
  tweeter_highpass  skipped
  subsonic_highpass skipped

== Result ==
PASS: look at the warnings of stand
```

**What it verifies:** every design is within its limits **and** its audit confirms the report. The configuration has no output above
0 dB, no negative delay, and a limiter on every routed output. An input that is refused, for example for a misspelled field, and a file
that cannot be read count as failures.

A warning passes and is printed. If your gate should be stricter, also fail when `gate.warned` is not empty.

A `skipped` check was **not** made. Here, the tweeters are behind the passive crossovers of the bookshelf speakers, and nobody said that
the sub is ported. For a bi-amp system use `--speaker-mode biamp`; for a ported sub, pass `ported_sub_channels` and `port_tuning_hz` to
`lint_dsp_config` ([DSP linter](../dsp-linter.md)).

To check your own configuration, exported as JSON:

```sh
PYTHONPATH=. python3 examples/python-sdk/03_garage_build_validator.py --config my-camilladsp.json --speaker-mode 2.1
```

In GitHub Actions, in a repository that contains `garage_audio/` and your copy of the script, these steps are enough:

```yaml
steps:
  - uses: actions/checkout@v4
  - uses: actions/setup-python@v5
    with:
      python-version: '3.13'
  - run: PYTHONPATH=. python3 examples/python-sdk/03_garage_build_validator.py
```

More: [mounting](../mounting-advisor.md), [vibration](../vibration-advisor.md).

### 4. Open door and neighbors

What arrives on the driveway, what gets over a 1.8 m fence, and the noise dose of a day in the shop:

```text
== Neighbor behind the fence, evening ==
Source            83.6 dBA at 1 m
Distance          -26.0 dB
Fence (Maekawa)   -6.8 dB at 1000 Hz, -5.1 dB in the bass
At the neighbor   50.7 dBA, limit 55 dBA, margin 4.3 dB
Cuts              master 0.0 dB, sub 0.0 dB
Verdict           warn, audit: pass, applied: False
...
== Neighbor behind the fence, quiet hours ==
...
At the neighbor   50.7 dBA, limit 45 dBA, margin -5.7 dB
Cuts              master -5.8 dB, sub -1.7 dB
Verdict           fail, audit: pass, applied: False
...
== Noise dose of a shop day (NIOSH) ==
table saw              30 min at 100.0 dBA, at the ear 90.0 dBA, dose 19.8 %
music with the fan on  120 min at 78.1 dBA, at the ear 78.1 dBA, dose 5.0 %
Whole day         24.9 % with hearing protection, 205.0 % without
Pause the music   True (while loud tools run)
Verdict           fail, audit: warn, applied: False
...
== Result ==
PASS: every report is genuine, nothing was applied, and no trim is a boost
```

**What it verifies:** the audit confirms each report, each report says that nothing was applied, and every trim is 0 dB or a cut.

**This script is a report, not a gate.** The verdict `fail` for the quiet hours and for the table saw is a finding about the plan, and the
exit status stays 0. `PASS` at the end does not mean that the evening is quiet enough. The noise limits are typical values, so check your
local ordinance. More: [open door](../open-door-advisor.md), [noise floor](../noise-floor-advisor.md).

## Use the audits in your own code

An `audit_...` function checks a plan that comes from somewhere else: from a file, from a language model, or from an automation that somebody
edited. It works the plan out again instead of believing it, and it is **fail-closed**: what is missing or cannot be read is a violation. The
audits on this page do not raise for a bad plan; they return a report.

### Genuine is not the same as safe

This is the easiest mistake to make. In the newer modules, `ok` of the audit says that the result really follows from its inputs. An honest
report about a dangerous mount passes. So look at both answers, and let only an explicit yes through:

```python
from garage_audio.mounting_advisor import audit_mounting_plan, evaluate_wall_mount


def check_mount(payload):
    """(allowed, reasons). Anything but a clear yes is a no."""
    try:
        result = evaluate_wall_mount(payload)
    except ValueError as error:  # unusable input is refused
        return False, [str(error)]
    audit = audit_mounting_plan({'function': 'evaluate_wall_mount', 'payload': payload}, result)
    allowed = (audit['ok'] is True                   # the result is genuine
               and audit['recomputed_ok'] is True    # and the mount itself is within the limits
               and result['applied'] is False)       # and it is only a plan
    return allowed, audit['violations'] + result['violations']


mount = {'speaker_mass_kg': 12, 'cantilever_arm_m': 0.25, 'bolt_vertical_spacing_m': 0.2, 'top_fastener_count': 2,
         'total_fastener_count': 4, 'substrate': 'wood_stud', 'fastener_size': 'lag_5/16', 'has_safety_tether': True}
drywall = {**mount, 'substrate': 'hollow_drywall', 'fastener_size': 'toggle_1/4'}

print(check_mount(mount))
print(audit_mounting_plan({'function': 'evaluate_wall_mount', 'payload': drywall}, evaluate_wall_mount(drywall))['ok'])
print(check_mount(drywall)[0])
print(check_mount({**mount, 'speaker_mas_kg': 12})[0])
```

```text
(True, [])
True
False
False
```

The second line is the trap: the audit of the drywall mount is `ok`, although the mount is not safe. `check_mount` refuses it, and also the
misspelled field.

| Audit | What to require |
|---|---|
| `audit_amp_matching_plan`, `audit_limiter_plan` | `ok` is true. It judges the plan itself |
| `audit_crossover_plan` | `safe` is true. There is no `ok` |
| `audit_mounting_plan`, `audit_open_door_plan` | `ok` and `recomputed_ok` are true |
| `audit_vibration_plan`, `audit_passive_network` | `ok` is true and `recomputed_severity` is `ok` or `warn` |
| `audit_noise_plan` | `ok` is true and `recomputed_status` is `pass` or `warn` |
| `lint_dsp_config`, which has no separate audit | `safe` is true |

### Read-only, and what `applied` tells you

None of the planners on this page plays, applies or changes anything. Most results say so with `"applied": false`, but not all:

| Results of | `applied` | `live_sound_changed` |
|---|---|---|
| Mounting, vibration, open door, noise floor, passive crossover, DSP linter | `false` | `false` |
| Amplifier matching, limiter | `false` | Not there |
| Crossover, room modes and SBIR, room decay, cut-only target fit | Not there | Not there |

So require `result['applied'] is False` where the field exists, and do not take a missing field for proof of anything. The field describes the
result. It cannot stop your own code from doing something with the plan.

### In an agent or an automation

1. **The model proposes numbers, your code calls the planner.** Do not let the model write the result as well.
2. **Audit right before you use a plan**, not only when it was made. Somebody may have changed the file in between.
3. **Stop on anything but a clear yes.** Return the violations to the agent, so that it can correct its inputs. Do not let it change the
   limits.
4. **Keep the applying separate.** Hand the plan to a person, or to the [Garage Audio tools](agent-integration.md), whose device worker
   enforces its own limits for every client.

For a home automation, let the exit status decide:

```sh
if PYTHONPATH=. python3 examples/python-sdk/03_garage_build_validator.py --config new.json; then
  echo "Within the limits. Ready for a person to look at."
else
  echo "Refused. Nothing was changed."
fi
```

**A passed audit is not a permission to play.** It says that the stated numbers are within the limits. It cannot know whether they are
true, and it does not replace the limits of the device worker. See [safety invariants](safety-invariants.md#the-audit-contract).

## Related

- [Try the measurement workflow with example data](measurement-walkthrough.md): the same data, with the command line
- [Safety invariants](safety-invariants.md): every hard limit, and where it is enforced
- [Connect an AI agent](agent-integration.md) and [set up your MCP client](mcp-client-setup.md): the planners as tools, without writing Python
- [Starter DSP profiles](starter-dsp-profiles.md): configurations to begin with
- [Garage build blueprints](garage-build-blueprints.md): complete builds with inputs for more advisors
- [Contribute an advisor](contributing-advisors.md): how these modules are made
