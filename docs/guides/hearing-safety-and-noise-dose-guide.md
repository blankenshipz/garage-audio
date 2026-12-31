# Hearing safety and noise dose guide

Half an hour at the table saw, the dust collector humming, and music loud enough to hear over both. It feels like a good Saturday, and your
ears add all of it up. This guide shows how to work out that sum, what hearing protection really takes off it, and why Garage Audio answers
noise by turning down and never by turning up.

> **The one rule: never use a speaker to drown out a tool.** Quieten the noise, protect your ears, or stop the music. The music comes on top
> of the noise, never in its place.

> **Disclaimer:** this is an **acoustic planning tool**. It is not a certified dosimeter, not a medical device and no medical advice, and it
> does not show that a workplace follows the law. A dose below 100 % does not protect everyone. If your ears ring or sound feels dull, stop
> and rest them. If that does not go away, see a doctor.

> **Status:** the preset values are **illustrative, made-up examples**, not measurements. Everything else is **calculated** from them. The
> script measures nothing, plays nothing and changes no setting.

| You want to | Go to |
|---|---|
| Get a first answer | [Quick start](#quick-start) |
| Know why turning up over a tool is so bad | [Level and time](#level-and-time) |
| See how long is too long | [Four yardsticks](#four-yardsticks) |
| Know what earmuffs really do | [Hearing protection](#hearing-protection) |
| Judge nail guns and hammer blows | [Impulse peaks](#impulse-peaks) |
| Understand the play cap and the limiter | [Why the play cap and the cuts](#why-the-play-cap-and-the-cuts) |
| See worked examples | [The seven presets](#the-seven-presets) |
| Enter your own day | [Plan your own day](#plan-your-own-day) |
| Get better numbers and quieter days | [Practical tips](#practical-tips) |
| Know what the numbers leave out | [What this does not check](#what-this-does-not-check) |

Files: [`plan_safe_session.py`](../../examples/hearing-safety/plan_safe_session.py), standard library only, and [its
tests](../../examples/hearing-safety/test_safe_session.py). Every level, dose and verdict comes from
[`garage_audio/hearing_safety_advisor.py`](../../garage_audio/hearing_safety_advisor.py). Its formulas, fields and limits are in the
[hearing safety advisor reference](../hearing-safety-advisor.md).

## The short version

1. **Measure at your ear**, with the tools running. Typical values are only a start.
2. **Add up the whole day.** The saw in the morning and the music in the evening are one dose.
3. **Every 3 dB more halves the time.** NIOSH allows 8 hours at 85 dBA, 4 hours at 88 dBA and 15 minutes at 100 dBA.
4. **Put the protection on before the tool starts** and take it off after it has stopped. A few minutes without it can cost more than hours
   with it.
5. **Use earplugs under earmuffs** for the loudest tools and anything that bangs.
6. **Turn the music down or off while a tool runs.** Unused dose is no reason to turn it up.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. `... (trimmed)` marks lines left out of an excerpt; all other lines are as printed.

```sh
python3 examples/hearing-safety/plan_safe_session.py --list-presets; echo "exit status: $?"
```

```text
Session presets (made-up example values, not measurements):
  chill-4h-garage [PASS]: Background music with a fan on, for exactly the 4 hours of the play cap.
  woodshop-dust-collector-warn [WARN]: Music next to a dust collector for 4 hours without
      protection. The collector makes most of the dose, so turning the music down hardly helps.
  loud-music-over-tools-fail [FAIL]: Music turned up until it drowns out a sander, for 90 minutes
      without protection.
  earmuffs-table-saw-then-music [WARN]: Table saw with earmuffs, then music with a fan on. The dose
      is low, but it warns: a bit more than 85 dBA is left under the earmuffs.
  impulse-peak-fail [FAIL]: Framing nailer close to the ear. The dose is low, but the impulses are
      above 140 dB, and earmuffs get no credit for peaks.
  planer-dual-protection [PASS]: Thickness planer with earplugs under earmuffs and no music.
  six-hour-radio-cap-warn [WARN]: Quiet radio for 6 hours: harmless for the ears, but over the
      4-hour play cap.

Ambient presets for --ambient-preset and for preset= in --segment (typical values):
  quiet_garage            45 dBA, peak  65 dB  closed garage, nothing running
  fan_hvac                62 dBA, peak  80 dB  fan, heater or air conditioner
  shop_vac                82 dBA, peak  98 dB  shop vacuum
  dust_collector          85 dBA, peak 100 dB  dust collector
  air_compressor          88 dBA, peak 106 dB  piston air compressor
  drill_press             86 dBA, peak 103 dB  drill press
  random_orbit_sander     90 dBA, peak 105 dB  random orbit sander
  router                  97 dBA, peak 113 dB  hand-held router
  table_saw               98 dBA, peak 115 dB  table saw while cutting
  miter_saw              100 dBA, peak 118 dB  miter saw while cutting
  planer                 101 dBA, peak 117 dB  thickness planer while cutting
  impact_wrench          102 dBA, peak 125 dB  pneumatic impact wrench
  angle_grinder          104 dBA, peak 122 dB  angle grinder on steel
  framing_nailer          99 dBA, peak 133 dB  pneumatic framing nailer
exit status: 0
```

The word in brackets is the verdict. The ambient presets are typical levels at the operator, for when you have no measurement yet.

Without options you get `chill-4h-garage`. This is the whole output:

```sh
python3 examples/hearing-safety/plan_safe_session.py; echo "exit status: $?"
```

```text
Safe listening session plan

Preset: chill-4h-garage
  Background music with a fan on, for exactly the 4 hours of the play cap.
  MADE-UP EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: PASS

Segments:
  Segment                Duration    Music  Ambient Combined Protect.   At ear     Peak    NIOSH
                              min      dBA      dBA      dBA       dB      dBA       dB   dose %
  music and fan               240     75.0     62.0     75.2        -     75.2     80.0      5.2

Totals of the day:
                           Dose %  TWA dBA
  NIOSH REL                   5.2     72.2
  OSHA PEL                    0.0      0.0
  OSHA action level           0.0      0.0
  240 min in total, at most 75.2 dBA at the ear, highest known peak 80.0 dB
  WHO weekly allowance: 3.3 % for one day like this (not judged)

Playback advice:
  Play cap               240 of 240 min
  Loudest music now      75.0 dBA
  Dose without music     0.2 %
  Dose below 100 %       music at most 87.9 dBA, cut 0.0 dB, limiter -1 dBFS
                         (a limit and no target: there is no need to turn it up)
  Dose below 50 %        music at most 84.9 dBA, cut 0.0 dB, limiter -1 dBFS
                         (a limit and no target: there is no need to turn it up)

Checks:
  - PASS  niosh_dose: The NIOSH dose of the day is 5.2 %, or 72.2 dBA over 8 hours.
  - PASS  osha_pel: The OSHA permissible exposure is used to 0.0 %.
  - PASS  osha_action_level: The OSHA action level is used to 0.0 %.
  - PASS  sustained_level: The loudest segment has 75.2 dBA at the ear.
  - PASS  peak: The highest known peak is 80.0 dB, well below the impulse ceiling of 140 dB. The
    peaks of the music were not given.
  - PASS  play_cap: 240 min of playback is inside the 4-hour play cap of Garage Audio (240 min).

Recommendations:
  - Keep the volume where it is. Unused dose is no reason to turn it up.

Notes:
  - All levels are steady averages (LAeq) at the ear of the listener, and nothing else is loud
    during the rest of the day.
  - Hearing protection is worn for the whole time of its segment. Even a few minutes without it undo
    most of the effect. Other people in the garage are not covered.
  - The niosh derating multiplies the NRR, which is meant for dBC levels. For dBA levels NIOSH takes
    off 7 dB more, so the real attenuation can be up to 7 dB less. The osha derating includes these
    7 dB.
  - The levels of the ambient presets are typical values. Real tools differ by 5 dB and more.
  - A lower limiter ceiling holds down the peaks and not the average, so the cut belongs on the
    volume first.
  - Read-only: nothing was changed. This judges stated values, is no measurement and is no medical
    advice. A dose below 100 % does not protect everyone. If your ears ring or sound feels dull,
    stop and rest them.
  - This is an acoustic planning tool. It is not a certified dosimeter, not a medical device and no
    medical advice. Measure at the ear before you rely on it.
exit status: 0
```

How to read it:

- **Combined** is music and noise together, outside the protection. **At ear** is what is left under it.
- **NIOSH dose %** is the share of what your ears should get in a day. The segments add up to the first line of the totals.
- **TWA** is the steady level that gives the same dose in 8 hours.
- **`music at most 87.9 dBA` is a limit and no target.** This evening uses 5.2 % of the dose, and the best thing to do with the rest is nothing.
- The status is the worst of the checks:

| | `WARN` | `FAIL` |
|---|---|---|
| NIOSH dose | From 50 % | From 100 % |
| OSHA PEL dose | | From 100 % |
| OSHA action level dose | From 100 % | |
| Level at the ear | Above 85 dBA | Above 100 dBA |
| Peak | From 130 dB | From 140 dB |
| Music | Above 240 min | |

**`WARN` also exits with 0**, and only `FAIL` with 1. An input that cannot be used exits with 2. A script that has to stop on warnings must
look at `status` in the `--json` output.

## Level and time

Noise wears out the hair cells in the inner ear, and they do not grow back. How much depends on two things: how loud it is, and for how
long. The dose puts both into one number, 100 % being the limit for a day:

```text
dose = 100 * (hours at level 1 / allowed hours at level 1 + hours at level 2 / allowed hours at level 2 + ...)
```

The trap is the decibel. **3 dB more is twice the sound energy**, although it sounds only a little louder. So NIOSH halves the allowed time
with every 3 dB. This is the **exchange rate**. OSHA uses 5 dB, which is more lenient: at high levels, it allows far more time.

### Why drowning out a tool goes wrong

Sources add up as energy, not as decibels:

```text
total = 10 * log10(10^(L1 / 10) + 10^(L2 / 10) + ...)
```

Two equal sources give 3 dB more than one. Now take a random orbit sander at 90 dBA and turn up the music next to it:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.hearing_safety_advisor import combine_spl_db, niosh_allowed_hours, niosh_dose_pct

print('music     with the sander   NIOSH allows   dose of 1 h')
print(f"off       {90:5.1f} dBA         {60 * niosh_allowed_hours(90):5.0f} min      {niosh_dose_pct(90, 1):6.1f} %")
for music in (75, 80, 85, 90, 93, 98):
    total = combine_spl_db(90, music)
    print(f'{music} dBA    {total:5.1f} dBA         {60 * niosh_allowed_hours(total):5.0f} min      '
          f'{niosh_dose_pct(total, 1):6.1f} %')
PY
```

```text
music     with the sander   NIOSH allows   dose of 1 h
off        90.0 dBA           151 min        39.7 %
75 dBA     90.1 dBA           147 min        40.9 %
80 dBA     90.4 dBA           137 min        43.7 %
85 dBA     91.2 dBA           115 min        52.3 %
90 dBA     93.0 dBA            75 min        79.6 %
93 dBA     94.8 dBA            50 min       119.3 %
98 dBA     98.6 dBA            21 min       292.1 %
```

- **Quiet music hardly adds to the dose**, but next to the sander you hardly hear it either.
- **As loud as the sander, it halves the time you have.**
- **Clearly above the sander**, at 98 dBA, 151 minutes have become 21. The sander is as loud as before, and now the speaker does
  most of the harm.

With a table saw or a dust collector it is the same sum from another starting point. The saw preset has 98 dBA by itself, so music that beats
it is in the range where NIOSH counts in minutes. The way out is less sound at the ear: [protection](#hearing-protection), distance, a quieter
machine, or a break for the music.

## Four yardsticks

| Yardstick | What it is | Sets the limit at | Exchange rate | In the report |
|---|---|---|---|---|
| **NIOSH REL** | Recommended limit | 85 dBA for 8 h a day | 3 dB | Judged; all playback advice follows it |
| **OSHA PEL** | Legal limit at work in the US | 90 dBA for 8 h a day | 5 dB | Judged; counts from 90 dBA |
| **OSHA action level** | From here, an employer needs a hearing conservation program | 85 dBA for 8 h a day | 5 dB | Warns; counts from 80 dBA |
| **WHO allowance** | For listening in your free time | 80 dBA for 40 h a **week** | 3 dB | Only reported |

This is how long each of them allows, from the functions of the advisor. For WHO, it is the time that uses up a whole week:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio import hearing_safety_advisor as advisor

def shown(hours):
    if hours is None:
        return 'not counted'
    return f'{hours:.1f} h' if hours >= 1 else f'{60 * hours:.1f} min'

print('   level        NIOSH     OSHA PEL  OSHA action     WHO week')
for level in (80, 82, 85, 88, 90, 91, 94, 97, 100, 103, 106):
    times = (advisor.niosh_allowed_hours(level), advisor.osha_pel_allowed_hours(level),
             advisor.osha_al_allowed_hours(level), 100 / advisor.who_weekly_pct(level, 1))
    print(f'{level:4} dBA' + ''.join(f'{shown(hours):>13}' for hours in times))
PY
```

```text
   level        NIOSH     OSHA PEL  OSHA action     WHO week
  80 dBA       25.4 h  not counted       16.0 h       40.0 h
  82 dBA       16.0 h  not counted       12.1 h       25.2 h
  85 dBA        8.0 h  not counted        8.0 h       12.6 h
  88 dBA        4.0 h  not counted        5.3 h        6.3 h
  90 dBA        2.5 h        8.0 h        4.0 h        4.0 h
  91 dBA        2.0 h        7.0 h        3.5 h        3.1 h
  94 dBA        1.0 h        4.6 h        2.3 h        1.6 h
  97 dBA     30.0 min        3.0 h        1.5 h     47.2 min
 100 dBA     15.0 min        2.0 h        1.0 h     23.6 min
 103 dBA      7.5 min        1.3 h     39.6 min     11.8 min
 106 dBA      3.8 min     52.2 min     26.1 min      5.9 min
```

- **"Not counted" does not mean safe.** It only means that this rule ignores the level.
- **The gap grows with the level.** At 100 dBA NIOSH allows 15 minutes and the OSHA PEL 2 hours. A day can be within the legal limit and
  still be a `FAIL` here; the [music over the sander](#loud-music-over-tools-fail) is one.
- **100 % is no line between safe and unsafe.** The report warns from 50 %, and less is better.
- **The WHO figure is for a week.** The [dust collector day](#woodshop-dust-collector-warn) uses 38.1 % of it, so three such days go over.

The rules for work assume that the rest of the day is quiet. A garage is often what comes *after* a noisy job, so count the job too.

## Hearing protection

The **noise reduction rating** (NRR) on the package comes from a laboratory, with a careful fit. On a real head, with glasses, hair and a
hurried morning, it is less. So the rating is **derated**:

| `--derating` | Kind | Attenuation |
|---|---|---|
| `osha` (default) | Any | `(NRR - 7) / 2`, never below 0 |
| `niosh` | `earmuff` | `NRR * 0.75` |
| `niosh` | `formable_earplug`, foam that you roll | `NRR * 0.50` |
| `niosh` | `premolded_earplug`, with ready-made flanges | `NRR * 0.30` |
| Both | `dual`, earplugs under earmuffs | The higher derated value of the two, plus 5 dB |

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.hearing_safety_advisor import derate_nrr

print('label   osha   niosh earmuff   niosh formable   niosh premolded')
for nrr in (20, 25, 30, 33):
    earmuff, foam, flanges = (derate_nrr(nrr, 'niosh', kind)
                              for kind in ('earmuff', 'formable_earplug', 'premolded_earplug'))
    print(f'NRR {nrr}  {derate_nrr(nrr):4.1f}   {earmuff:8.2f}        {foam:8.2f}         {flanges:8.2f}      dB')
PY
```

```text
label   osha   niosh earmuff   niosh formable   niosh premolded
NRR 20   6.5      15.00           10.00             6.00      dB
NRR 25   9.0      18.75           12.50             7.50      dB
NRR 30  11.5      22.50           15.00             9.00      dB
NRR 33  13.0      24.75           16.50             9.90      dB
```

**An NRR of 30 is not 30 dB.** By the default method it is 11.5 dB.

> **The `niosh` factors can promise up to 7 dB too much here.** They are meant for levels in dBC. For levels in dBA, which is what you enter,
> NIOSH takes off another 7 dB, and the advisor does **not** do that for you. The `osha` method has the 7 dB in it. Stay with `osha` unless
> you know why not.

### Compare the methods

`--compare-protection` puts all of them side by side, here for 45 minutes at the table saw:

```sh
python3 examples/hearing-safety/plan_safe_session.py --preset earmuffs-table-saw-then-music --compare-protection; echo "exit status: $?"
```

```text
... (trimmed)

Hearing protection compared:
  table saw: NRR 30, 98.0 dBA outside
  Method                             Protect.   At ear  Allowed    NIOSH
                                           dB      dBA        h   dose %
  osha, earmuff or earplug (used)       -11.5     86.5      5.7     13.3
  osha, dual                            -16.5     81.5     18.0      4.2
  niosh, earmuff                        -22.5     75.5     > 24      1.0
  niosh, formable_earplug               -15.0     83.0     12.7      5.9
  niosh, premolded_earplug               -9.0     89.0      3.2     23.6
  niosh, dual                           -27.5     70.5     > 24      0.3
  The niosh factors are meant for dBC levels: with dBA levels the real attenuation can be up to 7 dB
  less.

... (trimmed)
exit status: 0
```

The same label gives between 9 and 22.5 dB for a single protector. That is a spread of 1.0 to 23.6 % of the daily dose, and it is
why you should not plan close to a limit. It is also no shopping advice: the rows are ways to calculate, and a well-fitted foam plug beats a
loose earmuff.

### Two at once, but not twice

Earplugs under earmuffs do not add up, because sound also reaches the inner ear through the bones of the head. The advisor takes the better of
the two and adds 5 dB. That is worth having: at the saw above, the level at the ear drops from 86.5 to 81.5 dBA.

### Worn the whole time

Two hours at the saw with earmuffs, all the time:

```sh
python3 examples/hearing-safety/plan_safe_session.py \
  --segment label=muffs-on,duration=120,preset=table_saw,nrr=30,hpd=earmuff; echo "exit status: $?"
```

```text
... (trimmed)

Segments:
  Segment                Duration    Music  Ambient Combined Protect.   At ear     Peak    NIOSH
                              min      dBA      dBA      dBA       dB      dBA       dB   dose %
  muffs-on                    120        -     98.0     98.0    -11.5     86.5    115.0     35.4
  Protection, muffs-on: earmuff, NRR 30, osha derating.

Totals of the day:
                           Dose %  TWA dBA
  NIOSH REL                  35.4     80.5
  OSHA PEL                    0.0      0.0
  OSHA action level          30.8     76.5
  120 min in total, at most 86.5 dBA at the ear, highest known peak 115.0 dB
  WHO weekly allowance: 22.4 % for one day like this (not judged)

... (trimmed)
exit status: 0
```

And the same two hours with the earmuffs off for 12 minutes, a cut here and a cut there:

```sh
python3 examples/hearing-safety/plan_safe_session.py \
  --segment label=muffs-on,duration=108,preset=table_saw,nrr=30,hpd=earmuff \
  --segment label=muffs-off,duration=12,preset=table_saw; echo "exit status: $?"
```

```text
... (trimmed)

OVERALL STATUS: WARN

Segments:
  Segment                Duration    Music  Ambient Combined Protect.   At ear     Peak    NIOSH
                              min      dBA      dBA      dBA       dB      dBA       dB   dose %
  muffs-on                    108        -     98.0     98.0    -11.5     86.5    115.0     31.8
  muffs-off                    12        -     98.0     98.0        -     98.0    115.0     50.4
  Protection, muffs-on: earmuff, NRR 30, osha derating.

Totals of the day:
                           Dose %  TWA dBA
  NIOSH REL                  82.2     84.2
  OSHA PEL                    7.6     71.4
  OSHA action level          42.9     78.9
  120 min in total, at most 98.0 dBA at the ear, highest known peak 115.0 dB
  WHO weekly allowance: 52.2 % for one day like this (not judged)

... (trimmed)

Recommendations:
  - Wear hearing protection during: muffs-off.
  - The protection still leaves more than 85 dBA during: muffs-on. Check the fit, wear earplugs
    under earmuffs, or keep further away.
  - The noise without any music already makes 82.2 % of the daily NIOSH dose. Shorten it, quieten
    its source or wear hearing protection; do not drown it out with music.

... (trimmed)
exit status: 0
```

**Those 12 minutes do more than the other 108 together**, and the day goes from 35.4 to 82.2 %. Protection that you wear is better than
protection with a higher number that you keep taking off.

## Impulse peaks

A nail gun, a hammer on steel or a dropped plate is over before a dose can add up, but the peak can hurt the ear at once. So peaks have a
check of their own, whatever the dose: `WARN` from **130 dB** and `FAIL` from **140 dB**.

- **Protection gets no credit here.** The NRR describes steady noise and does not say how much of a bang gets through. The report shows the
  same peak with and without earmuffs. Wear them anyway, with earplugs under them.
- **A peak needs a peak meter**, in dBC or dBZ. The dBA display of a phone app averages, and its microphone clips. A low reading proves
  nothing.
- **An ambient preset brings a typical peak along**, 133 dB for the framing nailer. `--peak` replaces it.
- **The peaks of the music are not known** unless you give them, and the report says so.

[`impulse-peak-fail`](#impulse-peak-fail) below shows a `FAIL` with a dose of only 1.6 %.

## Why the play cap and the cuts

Three limits of Garage Audio make sense in this light. [Safety invariants](safety-invariants.md) says where each is enforced.

**Music stops after 4 hours (240 minutes).** The worker enforces it, a pause does not extend it, and the advice never goes beyond it. The cap is
a backstop for the forgotten system and the evening that never ends. **It is no promise that 4 hours are safe**, because the worker does not
know how loud it is at your ear:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.hearing_safety_advisor import MAX_PLAYBACK_DURATION_MIN, niosh_dose_pct

for level in (75, 80, 85, 88, 91, 94, 100):
    dose = niosh_dose_pct(level, MAX_PLAYBACK_DURATION_MIN / 60)
    print(f'{MAX_PLAYBACK_DURATION_MIN:.0f} min at {level:3} dBA: {dose:6.1f} % of the daily NIOSH dose')
PY
```

```text
240 min at  75 dBA:    5.0 % of the daily NIOSH dose
240 min at  80 dBA:   15.7 % of the daily NIOSH dose
240 min at  85 dBA:   50.0 % of the daily NIOSH dose
240 min at  88 dBA:  100.0 % of the daily NIOSH dose
240 min at  91 dBA:  200.0 % of the daily NIOSH dose
240 min at  94 dBA:  400.0 % of the daily NIOSH dose
240 min at 100 dBA: 1600.0 % of the daily NIOSH dose
```

At 88 dBA the cap and the NIOSH limit meet. Louder than that, your ears are done before the music is.

**Advice on volume is only ever a cut, 0 dB or less.** If there is dose left, the report says `cut 0.0 dB` and adds that there is no need to
turn it up. `assert_cut_only` in the advisor refuses anything above 0 dB.

**The limiter ceiling stays between -12.0 and -0.1 dBFS**, and the advice only ever lowers it, by the same dB as the volume. Two things to know:

- **The limiter does not protect your ears.** It holds down peaks and not the average, and the dose comes from the average. Turn the volume
  down first.
- **dBFS is not dBA.** The amplifier and the distance decide what a ceiling means at your ear. See [gain staging and the
  limiter](gain-staging-and-limiter-guide.md#the-hard-limits-of-garage-audio).

If the limiter cannot follow the whole cut, the rest belongs to the amplifier. Here the ceiling is already at -6 dBFS:

```sh
python3 examples/hearing-safety/plan_safe_session.py --preset loud-music-over-tools-fail --limiter -6; echo "exit status: $?"
```

```text
... (trimmed)

Playback advice:
  Play cap               90 of 240 min
  Loudest music now      98.0 dBA
  Dose without music     59.5 %
  Dose below 100 %       music at most 88.3 dBA, cut -9.7 dB, limiter -12 dBFS
                         and -3.7 dB more at the amplifier
                         or without a cut at most 9 min of music
  Dose below 50 %        not possible by any volume cut: the noise alone is too much

... (trimmed)

Recommendations:
  - Wear hearing protection during: music over the sander.
  - The noise without any music already makes 59.5 % of the daily NIOSH dose. Shorten it, quieten
    its source or wear hearing protection; do not drown it out with music.
  - Turn the volume or a DSP gain down by at least 9.7 dB, to 88.3 dBA of music at the loudest. Then
    the dose of the day is below 100 % and the music is not above 100 dBA at the ear.
  - Without a cut, stop the music after 9 min instead.
  - With the cut, lower the limiter ceiling from -6 to -12 dBFS, so that peaks stay down too.
  - The limiter cannot follow the whole cut: its floor is -12 dBFS. Take at least 3.7 dB of the cut
    at the amplifier or the system volume, or shorten the session.

... (trimmed)
exit status: 1
```

`--limiter` tells the planner where you are now. It changes the advice, never the verdict.

## The seven presets

One day in the workshop after another. The excerpts leave out the title, the notes at the end and what is not needed for the point.

### chill-4h-garage

`PASS`. The full output is in the [quick start](#quick-start). Four hours of music at 75 dBA with a fan on use 5.2 % of the dose. That is what
a normal evening should look like.

### woodshop-dust-collector-warn

```sh
python3 examples/hearing-safety/plan_safe_session.py --preset woodshop-dust-collector-warn; echo "exit status: $?"
```

```text
... (trimmed)

Preset: woodshop-dust-collector-warn
  Music next to a dust collector for 4 hours without protection. The collector makes most of the
  dose, so turning the music down hardly helps.
  MADE-UP EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: WARN

Segments:
  Segment                Duration    Music  Ambient Combined Protect.   At ear     Peak    NIOSH
                              min      dBA      dBA      dBA       dB      dBA       dB   dose %
  dust collector              240     78.0     85.0     85.8        -     85.8    100.0     60.0

Totals of the day:
                           Dose %  TWA dBA
  NIOSH REL                  60.0     82.8
  OSHA PEL                    0.0      0.0
  OSHA action level          55.8     80.8
  240 min in total, at most 85.8 dBA at the ear, highest known peak 100.0 dB
  WHO weekly allowance: 38.1 % for one day like this (not judged)

Playback advice:
  Play cap               240 of 240 min
  Loudest music now      78.0 dBA
  Dose without music     50.0 %
  Dose below 100 %       music at most 84.9 dBA, cut 0.0 dB, limiter -1 dBFS
                         (a limit and no target: there is no need to turn it up)
  Dose below 50 %        not possible by any volume cut: the noise alone is too much

Checks:
  - WARN  niosh_dose: The NIOSH dose of the day is 60.0 %, or 82.8 dBA over 8 hours.
  - PASS  osha_pel: The OSHA permissible exposure is used to 0.0 %.
  - PASS  osha_action_level: The OSHA action level is used to 55.8 %.
  - WARN  sustained_level: The loudest segment has 85.8 dBA at the ear.
  - PASS  peak: The highest known peak is 100.0 dB, well below the impulse ceiling of 140 dB. The
    peaks of the music were not given.
  - PASS  play_cap: 240 min of playback is inside the 4-hour play cap of Garage Audio (240 min).

Recommendations:
  - The noise without any music already makes 50.0 % of the daily NIOSH dose. Shorten it, quieten
    its source or wear hearing protection; do not drown it out with music.
  - No volume cut brings the day below 50 %. Less noise has to come first.
  - For long listening keep music and noise together at or below 85 dBA at the ear.

... (trimmed)
exit status: 0
```

**The music is not the problem here.** Without any, the dust collector still makes 50.0 %, so no volume cut gets the day below that. This is
where people reach for the volume knob, and it is the wrong knob. Earmuffs with an NRR of 25 change the day:

```sh
python3 examples/hearing-safety/plan_safe_session.py --preset woodshop-dust-collector-warn --nrr 25 --hpd-type earmuff; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  --nrr 25
  --hpd-type earmuff

OVERALL STATUS: PASS

Segments:
  Segment                Duration    Music  Ambient Combined Protect.   At ear     Peak    NIOSH
                              min      dBA      dBA      dBA       dB      dBA       dB   dose %
  dust collector              240     78.0     85.0     85.8     -9.0     76.8    100.0      7.5
  Protection, dust collector: earmuff, NRR 25, osha derating.

Totals of the day:
                           Dose %  TWA dBA
  NIOSH REL                   7.5     73.8
  OSHA PEL                    0.0      0.0
  OSHA action level           0.0      0.0
  240 min in total, at most 76.8 dBA at the ear, highest known peak 100.0 dB
  WHO weekly allowance: 4.8 % for one day like this (not judged)

Playback advice:
  Play cap               240 of 240 min
  Loudest music now      78.0 dBA
  Dose without music     6.2 %
  Dose below 100 %       music at most 96.7 dBA, cut 0.0 dB, limiter -1 dBFS
                         (a limit and no target: there is no need to turn it up)
  Dose below 50 %        music at most 93.4 dBA, cut 0.0 dB, limiter -1 dBFS
                         (a limit and no target: there is no need to turn it up)

... (trimmed)
exit status: 0
```

From 60.0 to 7.5 %. But look at `music at most 96.7 dBA`. **That is outside the earmuffs.** Anybody without them would get all of it, which is
one more reason why this is a limit and not a target. The [noise floor advisor](../noise-floor-advisor.md) is stricter and recommends pausing
the music from 80 dBA of tool noise.

### loud-music-over-tools-fail

```sh
python3 examples/hearing-safety/plan_safe_session.py --preset loud-music-over-tools-fail; echo "exit status: $?"
```

```text
... (trimmed)

Preset: loud-music-over-tools-fail
  Music turned up until it drowns out a sander, for 90 minutes without protection.
  MADE-UP EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: FAIL

Segments:
  Segment                Duration    Music  Ambient Combined Protect.   At ear     Peak    NIOSH
                              min      dBA      dBA      dBA       dB      dBA       dB   dose %
  music over the sander        90     98.0     90.0     98.6        -     98.6    105.0    438.1

Totals of the day:
                           Dose %  TWA dBA
  NIOSH REL                 438.1     91.4
  OSHA PEL                   62.1     86.6
  OSHA action level         124.2     86.6
  90 min in total, at most 98.6 dBA at the ear, highest known peak 105.0 dB
  WHO weekly allowance: 278.2 % for one day like this (not judged)

Playback advice:
  Play cap               90 of 240 min
  Loudest music now      98.0 dBA
  Dose without music     59.5 %
  Dose below 100 %       music at most 88.3 dBA, cut -9.7 dB, limiter -10.7 dBFS
                         or without a cut at most 9 min of music
  Dose below 50 %        not possible by any volume cut: the noise alone is too much

Checks:
  - FAIL  niosh_dose: The NIOSH dose of the day is 438.1 %, or 91.4 dBA over 8 hours.
  - PASS  osha_pel: The OSHA permissible exposure is used to 62.1 %.
  - WARN  osha_action_level: The OSHA action level is used to 124.2 %.
  - WARN  sustained_level: The loudest segment has 98.6 dBA at the ear.
  - PASS  peak: The highest known peak is 105.0 dB, well below the impulse ceiling of 140 dB. The
    peaks of the music were not given.
  - PASS  play_cap: 90 min of playback is inside the 4-hour play cap of Garage Audio (240 min).

Recommendations:
  - Wear hearing protection during: music over the sander.
  - The noise without any music already makes 59.5 % of the daily NIOSH dose. Shorten it, quieten
    its source or wear hearing protection; do not drown it out with music.
  - Turn the volume or a DSP gain down by at least 9.7 dB, to 88.3 dBA of music at the loudest. Then
    the dose of the day is below 100 % and the music is not above 100 dBA at the ear.
  - Without a cut, stop the music after 9 min instead.
  - With the cut, lower the limiter ceiling from -1 to -10.7 dBFS, so that peaks stay down too.

... (trimmed)
exit status: 1
```

**Four daily doses in an hour and a half**, and the exit status is 1. Three things stand out:

- **The OSHA PEL passes** at 62.1 %. Legal at work is not the same as good for your ears.
- **9 minutes** of this music are all that fits.
- **Even the full cut of 9.7 dB only gets the day just below 100 %.** The sander alone makes 59.5 %. Protection comes first, then the cut.

### earmuffs-table-saw-then-music

```sh
python3 examples/hearing-safety/plan_safe_session.py --preset earmuffs-table-saw-then-music; echo "exit status: $?"
```

```text
... (trimmed)

Preset: earmuffs-table-saw-then-music
  Table saw with earmuffs, then music with a fan on. The dose is low, but it warns: a bit more than
  85 dBA is left under the earmuffs.
  MADE-UP EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: WARN

Segments:
  Segment                Duration    Music  Ambient Combined Protect.   At ear     Peak    NIOSH
                              min      dBA      dBA      dBA       dB      dBA       dB   dose %
  table saw                    45        -     98.0     98.0    -11.5     86.5    115.0     13.3
  music and fan               150     78.0     62.0     78.1        -     78.1     80.0      6.4
  Protection, table saw: earmuff, NRR 30, osha derating.

Totals of the day:
                           Dose %  TWA dBA
  NIOSH REL                  19.6     78.0
  OSHA PEL                    0.0      0.0
  OSHA action level          11.5     69.4
  195 min in total, at most 86.5 dBA at the ear, highest known peak 115.0 dB
  WHO weekly allowance: 12.5 % for one day like this (not judged)

... (trimmed)

Checks:
  - PASS  niosh_dose: The NIOSH dose of the day is 19.6 %, or 78.0 dBA over 8 hours.
  - PASS  osha_pel: The OSHA permissible exposure is used to 0.0 %.
  - PASS  osha_action_level: The OSHA action level is used to 11.5 %.
  - WARN  sustained_level: The loudest segment has 86.5 dBA at the ear.
  - PASS  peak: The highest known peak is 115.0 dB, well below the impulse ceiling of 140 dB. The
    peaks of the music were not given.
  - PASS  play_cap: 150 min of playback is inside the 4-hour play cap of Garage Audio (240 min).

Recommendations:
  - The protection still leaves more than 85 dBA during: table saw. Check the fit, wear earplugs
    under earmuffs, or keep further away.

... (trimmed)
exit status: 0
```

The right order: protect, cut, stop the saw, then listen. The saw still makes most of the dose, 13.3 of 19.6 %. The `WARN` comes from the
86.5 dBA under the earmuffs, and earplugs under them would clear it, as the [comparison](#compare-the-methods) shows.

### impulse-peak-fail

```sh
python3 examples/hearing-safety/plan_safe_session.py --preset impulse-peak-fail; echo "exit status: $?"
```

```text
... (trimmed)

Preset: impulse-peak-fail
  Framing nailer close to the ear. The dose is low, but the impulses are above 140 dB, and earmuffs
  get no credit for peaks.
  MADE-UP EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: FAIL

Segments:
  Segment                Duration    Music  Ambient Combined Protect.   At ear     Peak    NIOSH
                              min      dBA      dBA      dBA       dB      dBA       dB   dose %
  framing nailer               30        -     88.0     88.0     -9.0     79.0    141.0      1.6
  Protection, framing nailer: earmuff, NRR 25, osha derating.

Totals of the day:
                           Dose %  TWA dBA
  NIOSH REL                   1.6     67.0
  OSHA PEL                    0.0      0.0
  OSHA action level           0.0      0.0
  30 min in total, at most 79.0 dBA at the ear, highest known peak 141.0 dB
  WHO weekly allowance: 1.0 % for one day like this (not judged)

... (trimmed)

Checks:
  - PASS  niosh_dose: The NIOSH dose of the day is 1.6 %, or 67.0 dBA over 8 hours.
  - PASS  osha_pel: The OSHA permissible exposure is used to 0.0 %.
  - PASS  osha_action_level: The OSHA action level is used to 0.0 %.
  - PASS  sustained_level: The loudest segment has 79.0 dBA at the ear.
  - FAIL  peak: The highest known peak is 141.0 dB, at or above the impulse ceiling of 140 dB.

Recommendations:
  - Avoid the impulses during: framing nailer. Use a quieter tool or method or keep further away,
    and wear earplugs under earmuffs near them.

... (trimmed)
exit status: 1
```

Everything passes but the peak, and that is enough for a `FAIL`. **A low dose does not make up for a bang.** Screws, a quieter nailer or more
distance do. No setting of the music matters here.

### planer-dual-protection

```sh
python3 examples/hearing-safety/plan_safe_session.py --preset planer-dual-protection; echo "exit status: $?"
```

```text
... (trimmed)

Preset: planer-dual-protection
  Thickness planer with earplugs under earmuffs and no music.
  MADE-UP EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: PASS

Segments:
  Segment                Duration    Music  Ambient Combined Protect.   At ear     Peak    NIOSH
                              min      dBA      dBA      dBA       dB      dBA       dB   dose %
  planer                       30        -    101.0    101.0    -18.0     83.0    117.0      3.9
  Protection, planer: dual, NRR 30 over an earplug with NRR 33, osha derating.

Totals of the day:
                           Dose %  TWA dBA
  NIOSH REL                   3.9     71.0
  OSHA PEL                    0.0      0.0
  OSHA action level           4.7     63.0
  30 min in total, at most 83.0 dBA at the ear, highest known peak 117.0 dB
  WHO weekly allowance: 2.5 % for one day like this (not judged)

... (trimmed)

Checks:
  - PASS  niosh_dose: The NIOSH dose of the day is 3.9 %, or 71.0 dBA over 8 hours.
  - PASS  osha_pel: The OSHA permissible exposure is used to 0.0 %.
  - PASS  osha_action_level: The OSHA action level is used to 4.7 %.
  - PASS  sustained_level: The loudest segment has 83.0 dBA at the ear.
  - PASS  peak: The highest known peak is 117.0 dB, well below the impulse ceiling of 140 dB.

Recommendations:
  - Nothing has to change for this day.

... (trimmed)
exit status: 0
```

The loudest machine of the presets, and a `PASS`: 101 dBA outside, 83.0 dBA at the ear. It takes both protectors, worn for all of the 30
minutes, and no music.

### six-hour-radio-cap-warn

```sh
python3 examples/hearing-safety/plan_safe_session.py --preset six-hour-radio-cap-warn; echo "exit status: $?"
```

```text
... (trimmed)

Preset: six-hour-radio-cap-warn
  Quiet radio for 6 hours: harmless for the ears, but over the 4-hour play cap.
  MADE-UP EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: WARN

Segments:
  Segment                Duration    Music  Ambient Combined Protect.   At ear     Peak    NIOSH
                              min      dBA      dBA      dBA       dB      dBA       dB   dose %
  radio                       360     68.0     62.0     69.0        -     69.0     80.0      1.8

Totals of the day:
                           Dose %  TWA dBA
  NIOSH REL                   1.8     67.7
  OSHA PEL                    0.0      0.0
  OSHA action level           0.0      0.0
  360 min in total, at most 69.0 dBA at the ear, highest known peak 80.0 dB
  WHO weekly allowance: 1.2 % for one day like this (not judged)

Playback advice:
  Play cap               360 of 240 min, EXCEEDED
  Loudest music now      68.0 dBA
  Dose without music     0.4 %
  Dose below 100 %       music at most 87.9 dBA, cut 0.0 dB, limiter -1 dBFS
                         (a limit and no target: there is no need to turn it up)
  Dose below 50 %        music at most 84.9 dBA, cut 0.0 dB, limiter -1 dBFS
                         (a limit and no target: there is no need to turn it up)

Checks:
  - PASS  niosh_dose: The NIOSH dose of the day is 1.8 %, or 67.7 dBA over 8 hours.
  - PASS  osha_pel: The OSHA permissible exposure is used to 0.0 %.
  - PASS  osha_action_level: The OSHA action level is used to 0.0 %.
  - PASS  sustained_level: The loudest segment has 69.0 dBA at the ear.
  - PASS  peak: The highest known peak is 80.0 dB, well below the impulse ceiling of 140 dB. The
    peaks of the music were not given.
  - WARN  play_cap: 360 min of playback is over the 4-hour play cap of Garage Audio (240 min).

Recommendations:
  - Stop playback after 240 min; that is the 4-hour play cap of Garage Audio.

... (trimmed)
exit status: 0
```

The ears are fine with 1.8 %. The `WARN` is only about the 4-hour cap, which holds for quiet music too. The live system would stop by itself.

## Plan your own day

Give one `--segment` for each part of the day. Together they replace the preset:

```sh
python3 examples/hearing-safety/plan_safe_session.py \
  --segment label=sanding,duration=60,preset=random_orbit_sander,music=75,nrr=28,hpd=earmuff \
  --segment label=assembly,duration=120,music=76,preset=quiet_garage \
  --segment label=vacuuming,duration=15,preset=shop_vac; echo "exit status: $?"
```

```text
... (trimmed)

Segments: your own, from --segment

OVERALL STATUS: PASS

Segments:
  Segment                Duration    Music  Ambient Combined Protect.   At ear     Peak    NIOSH
                              min      dBA      dBA      dBA       dB      dBA       dB   dose %
  sanding                      60     75.0     90.0     90.1    -10.5     79.6    105.0      3.6
  assembly                    120     76.0     45.0     76.0        -     76.0     65.0      3.1
  vacuuming                    15        -     82.0     82.0        -     82.0     98.0      1.6
  Protection, sanding: earmuff, NRR 28, osha derating.

Totals of the day:
                           Dose %  TWA dBA
  NIOSH REL                   8.3     74.2
  OSHA PEL                    0.0      0.0
  OSHA action level           2.1     57.0
  195 min in total, at most 82.0 dBA at the ear, highest known peak 105.0 dB
  WHO weekly allowance: 5.3 % for one day like this (not judged)

Playback advice:
  Play cap               180 of 240 min
  Loudest music now      76.0 dBA
  Dose without music     5.1 %
  Dose below 100 %       music at most 90.6 dBA, cut 0.0 dB, limiter -1 dBFS
                         (a limit and no target: there is no need to turn it up)
  Dose below 50 %        music at most 87.3 dBA, cut 0.0 dB, limiter -1 dBFS
                         (a limit and no target: there is no need to turn it up)

Checks:
  - PASS  niosh_dose: The NIOSH dose of the day is 8.3 %, or 74.2 dBA over 8 hours.
  - PASS  osha_pel: The OSHA permissible exposure is used to 0.0 %.
  - PASS  osha_action_level: The OSHA action level is used to 2.1 %.
  - PASS  sustained_level: The loudest segment has 82.0 dBA at the ear.
  - PASS  peak: The highest known peak is 105.0 dB, well below the impulse ceiling of 140 dB. The
    peaks of the music were not given.
  - PASS  play_cap: 180 min of playback is inside the 4-hour play cap of Garage Audio (240 min).

Recommendations:
  - Keep the volume where it is. Unused dose is no reason to turn it up.

... (trimmed)
exit status: 0
```

- **`music` and `ambient` are levels at your ear, but outside the protection.** The planner takes the attenuation off by itself. Do not do it
  twice.
- **`preset` is an ambient preset** from the list above. Use `ambient=` with your own measurement instead, never both.
- **The keys** are `label`, `duration`, `music`, `ambient`, `preset`, `peak`, `nrr`, `hpd`, `derating` and `earplug_nrr`.
- **Look at the parts and not only at the sum.** The 15 minutes with the shop vacuum and without protection make 1.6 %, nearly half as much as
  the whole hour of sanding with it.

To change one value of a preset with a single session, use options such as `--music-spl`, `--duration` or `--nrr`. A preset with several
segments refuses them, because it is not clear which part you mean:

```sh
python3 examples/hearing-safety/plan_safe_session.py --preset earmuffs-table-saw-then-music --nrr 25; echo "exit status: $?"
```

```text
error: --nrr: preset earmuffs-table-saw-then-music has 2 segments; describe the day with --segment instead
exit status: 2
```

`--help` lists all options, and `--json` prints the whole report for programs.

## Practical tips

**Measure**

- **Hold the meter where your ear is** while you work, not on the bench and not next to the speaker.
- **Use dBA, slow, and an average (LAeq)** over a typical stretch of work. Take the peak separately in dBC or dBZ.
- **A phone app is a start.** It can be off by several dB, and loud noise overloads the microphone. Near a limit, use a real meter.
- **Measure noise alone and music alone** and enter both. If you can only measure them together, enter that as `ambient` and leave `music` out.
  The dose is right, but then there is no advice on the volume and no check of the play cap.
- **No meter?** If you have to raise your voice at arm's length, assume that you need protection.

**Protect**

- **Foam plugs:** roll them thin, pull the ear up and back, push the plug in and hold it until it has expanded.
- **Earmuffs:** the cushions must seal all around. Safety glasses, hair and caps break the seal. Replace hard or cracked cushions.
- **Hang them on the machine**, so that you have them in your hand before the switch.
- **Do not turn up the speakers to hear them through your earmuffs.** Everybody without earmuffs gets the full level.
- **You still have to hear warnings.** Do not take more protection than you need, and look around more often.

**Make less noise**

- **Distance helps, less indoors than outdoors,** because the room throws the sound back. Put the dust collector or the compressor behind a
  wall, and move the *speaker closer* to you so that it can play more quietly. The [speech guide](speech-clarity-and-workshop-pa-guide.md)
  does the sums.
- **Sharp blades, full bearings and a box around the compressor** help everybody, all day.
- **Bundle the loud cuts**, then switch off and listen. That way the protection stays on and the music can stay low.
- **Do not open the door instead of turning down.** It moves the problem to the [neighbors](neighbor-noise-and-open-door.md), and the tool at
  your ear stays loud.
- **In a group of zones, set the level in each zone.** The [zone sync and garage climate guide](zone-sync-and-garage-climate-guide.md) lines them
  up with delays and cuts only.

**Rest**

- **Give your ears quiet hours** after a loud day. Ringing or dull hearing means that it was too much, whatever the dose says.

## What this does not check

`hearing_safety_advisor.py` is a calculator with clear rules. It knows what you type in and nothing else:

- **It judges stated values and measures nothing.** A wrong level gives a wrong dose with one neat decimal.
- **The ambient presets are typical values. Real tools differ by 5 dB and more.** With NIOSH's 3 dB rule, 5 dB is more than three times the
  dose.
- **One steady level per segment.** The start of a cut, a scream in hardwood or a loud chorus is only in it if your average has it.
- **No frequencies.** It takes levels in dBA and peaks in dBC or dBZ as they are. It does not look at a spectrum, does not convert between
  them, and does not know that protection works less well against bass.
- **The derating is a rule of thumb** for many heads, and yours may do worse. `niosh` can promise up to 7 dB too much for dBA.
- **It believes that the protection is worn** for the whole segment.
- **Peaks of the music are not known** unless you give them, and without a peak and an ambient preset, peaks are not judged at all. It does not
  count impulses either: one bang and a thousand get the same verdict.
- **WHO is only reported.** No verdict depends on it, and nobody adds up your week.
- **Only one person is covered.** Children, visitors and the neighbor in the doorway are not. Children and people with hearing damage need
  lower levels.
- **Only the day you describe.** The job before, the concert after and the drive home count only if you enter them. Some solvents and exhaust
  gases harm hearing too, and are not in it.
- **It is not a compliance tool.** An employer needs real measurements and a hearing conservation program.
- **It is no medical advice**, and a `PASS` is no promise.
- **It switches nothing.** You turn the knob, and only a measurement shows that it worked.

## Run the tests

```sh
python3 -m unittest examples/hearing-safety/test_safe_session.py
```

## Where next

- [Hearing safety advisor](../hearing-safety-advisor.md): all formulas, fields and limits, and the use from Python
- [Speech clarity and workshop PA](speech-clarity-and-workshop-pa-guide.md): understand a voice in a loud shop without more level
- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): what the limiter does protect
- [Safety invariants](safety-invariants.md): every hard limit and where it is enforced
- [Neighbor noise and the open garage door](neighbor-noise-and-open-door.md): the other ears
- [Zone sync, open door and garage climate](zone-sync-and-garage-climate-guide.md): several zones that play together
- [Headphone and workbench monitoring](headphone-and-workbench-monitoring.md#hearing-dose): the same dose, in headphones
