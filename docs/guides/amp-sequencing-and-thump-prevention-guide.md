# Amplifier sequencing and thump prevention

You switch off the rack after a good evening, and the speakers go *thump*. Or the power comes back at three in the morning, and every amplifier in the garage
wakes up before the computer does. This guide shows in which order to switch a rig on and off, how long to wait, how to start several big amplifiers on one
garage circuit, and what your smart plugs should do after an outage. A small script checks your times and values first.

> **The one rule: amplifiers go on last and off first.** Everything else on this page is about how long to wait, and about what happens when nobody is there.

> **Turn the volume down before you try a new order**, and keep the tweeters disconnected or behind their
> [series capacitor](hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters) for the first attempt with an active rig.

> **Status:** the presets of the script are **illustrative values** and not measurements. The script judges what you type in. It switches, measures and applies
> nothing, and it is not an electrical inspection.

| You want to | Go to |
|---|---|
| Get a first answer from the script | [Quick start](#quick-start) |
| Choose between a strip, a sequencer, a trigger and smart plugs | [Four ways to switch a rack](#four-ways-to-switch-a-rack) |
| Know why it thumps | [Why it thumps](#why-it-thumps) |
| Look up the order and the waiting times | [The order and the delays](#the-order-and-the-delays) |
| Start several class AB amplifiers on 15 A | [Stagger the amplifiers](#stagger-the-amplifiers) |
| Set smart plugs for the next outage | [After a power outage](#after-a-power-outage) |
| Set the limiter, the play cap and the mute | [DSP safety](#dsp-safety) |
| See all presets, options and JSON | [The ten presets](#the-ten-presets), [Your own rack](#your-own-rack), [JSON for scripts](#json-for-scripts) |
| Know what a `PASS` does not tell you | [Verifier Limits](#verifier-limits) |

| File | What it is |
|---|---|
| [`verify_power_sequence.py`](../../examples/amp-sequencing/verify_power_sequence.py) | The verifier. Standard library only, read-only, no network |
| [`test_power_sequence.py`](../../examples/amp-sequencing/test_power_sequence.py) | Its tests |

## The short version

1. **On:** host, DAC, mixer, subwoofer, main amplifier, tweeter amplifier. **Off:** exactly the reverse.
2. **Wait until the host is ready, not until it has power.** Ready means that CamillaDSP runs. Then wait 3 s or more before the first amplifier.
3. **After the last amplifier is off, wait 2 s or more** before you touch anything upstream.
4. **Leave 2 to 3 s between two amplifiers**, so that their starting currents do not add up.
5. **After an outage, amplifiers stay off** until somebody, or a trigger from the running host, starts the sequence.
6. **Start the DSP muted**, and raise the volume with a ramp.
7. **The limiter does not stop a thump of the DAC.** That noise is made behind the DSP.

## Safety first

- **Never lift a safety earth.** No cheater plug, no cut ground pin, not even to test for hum.
- **Never fit a larger breaker or fuse.** If the breaker trips at the start, stagger the start. The breaker protects the wire in the wall.
- **Never bypass a GFCI or RCD.** If it trips, find out why.
- **Leave mains wiring to an electrician**: outlets, circuits, contactors, and any relay that switches mains. Buy a listed sequencer or PDU instead of building
  one. The 12 V side of a finished trigger product is yours, the mains side is not.
- **Check the rating of every strip, plug and relay**, also for the starting current. The verifier only knows the breaker.

More in [Power, grounding, climate and rack safety](power-and-rack-safety.md#rules-without-exception).

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. The lines after `$` are commands. Everything below them is what the command
prints, without changes. Where only a part is of interest, `sed` or `grep` in the command cuts it out.

Without options, the script checks a rack that is switched by hand:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py; echo "exit status: $?"
Power sequence

Preset: single-strip-hand-sequenced
  Everything on one strip and switched by hand. The amplifiers have soft power buttons and stay off
  after an outage.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

1. Power-up order: PASS
        At  Device              Role            Ready at   Running  Starting
       0 s  host                host_dsp            30 s     0.2 A     2.1 A
       2 s  usb_dac             usb_dac              4 s     0.1 A     1.4 A
       4 s  mixer               preamp_mixer         5 s     0.2 A     2.1 A
      40 s  sub                 active_sub          40 s     1.0 A     8.2 A
      43 s  main                main_amp            43 s     2.4 A    23.8 A
  [PASS] POWER_UP_ORDER_OK: Every upstream device is ready before the first amplifier goes on.

2. Power-down order: PASS
        At  Device              Role
       0 s  main                main_amp
       3 s  sub                 active_sub
      14 s  mixer               preamp_mixer
      16 s  usb_dac             usb_dac
      20 s  host                host_dsp
  [PASS] POWER_DOWN_ORDER_OK: Every amplifier is off before the first upstream device goes off.

3. Settling and discharge delays: PASS
  Settling          10 s (passes from 3 s, fails below 1 s)
  Discharge         11 s (passes from 2 s, fails below 0 s)
  Amplifier step    3 s at least
  [PASS] SETTLE_OK: sub goes on 10 s after host is ready.
  [PASS] DISCHARGE_OK: mixer goes off 11 s after sub.

4. Starting current and staggering: PASS
  Circuit           15 A at 120 V; warns above 45 A, fails above 75 A
  Start at 0 s      2.1 A = 2.1 A starting + 0.0 A running, 0.14 times the rating: host
  Start at 2 s      1.6 A = 1.4 A starting + 0.2 A running, 0.11 times the rating: usb_dac
  Start at 4 s      2.4 A = 2.1 A starting + 0.3 A running, 0.16 times the rating: mixer
  Start at 40 s     8.8 A = 8.2 A starting + 0.6 A running, 0.58 times the rating: sub
  Start at 43 s     25.4 A = 23.8 A starting + 1.6 A running, 1.69 times the rating: main
  [PASS] INRUSH_OK: The worst start is at 43 s with about 25.4 A, 1.7 times the 15 A of the breaker.
  [PASS] RUNNING_LOAD_OK: Everything together draws 4.0 A of 15 A.
  [PASS] LASTING_LOAD_OK: The load stays within 12 A (80 % of the breaker, NEC).

5. After a power outage: PASS
  Restore policy    off, host-ready 12 V trigger no
  All at once       37.6 A, 2.50 times the rating, if nothing held a device back
  [PASS] RESTORE_OFF: Everything stays off after an outage until somebody starts the sequence.

6. Limiter, play cap and boot mute: PASS
  Settings          limiter -1 dBFS, play cap 240 min, boot mute or soft ramp yes
  [PASS] LIMITER_AND_PLAY_CAP_OK: The limiter ceiling of -1 dBFS is within -12 to -0.1 dBFS, and 240
    min is within the play cap of 240 min.
  [PASS] BOOT_MUTE_OK: The DSP starts muted or with a soft ramp.

Recommendations:
  - None. The sequence can stay as it is.

Read-only: nothing was switched or changed. These are planning figures, not an electrical
inspection. Turn the volume down before you try a new order, never lift a safety earth, never fit a
larger breaker, and leave mains wiring to an electrician.

STATUS: PASS
exit status: 0
```

There are six checks. The worst finding decides the status:

| Status | Meaning | Exit status |
|---|---|---|
| `PASS` | Nothing to complain about in what you stated | 0 |
| `WARN` | It can work, but it depends on luck, on one device or on short times | **0** |
| `FAIL` | A thump, or a breaker that is likely to trip | 1 |
| None, one line `error:` | Invalid input; nothing was judged | 2 |

**A `WARN` exits with 0**, so a script that has to notice it must read `status` in the [JSON](#json-for-scripts).

## Four ways to switch a rack

| Setup | Good | Bad | Preset |
|---|---|---|---|
| **One power strip, by hand** | Cheap, nothing to configure | Depends on your memory. Guests and tired people get it wrong | `single-strip-hand-sequenced` |
| **Sequenced rack PDU** | One button, the same order and steps every time | Costs more. Most count seconds and do not know whether the host is ready | `sequenced-rack-pdu` |
| **12 V trigger and relay chain** | The amplifiers wait for the *running* host | More parts, and somebody has to test the trigger | `12v-trigger-relay-chain` |
| **Smart plugs and automation** | Flexible, works with a schedule | Depends on the network, and on what each plug does after an outage | `smart-plug-automation-host-ready` |

This is how the four compare in the verifier:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --all | sed -n '/^Status/,/smart-plug/p'
Status  Preset                               Up    Down  Delays  Inrush  Outage  DSP   Worst start
PASS    single-strip-hand-sequenced          PASS  PASS  PASS    PASS    PASS    PASS       1.69 x
PASS    sequenced-rack-pdu                   PASS  PASS  PASS    PASS    PASS    PASS       1.27 x
PASS    12v-trigger-relay-chain              PASS  PASS  PASS    PASS    PASS    PASS       0.29 x
WARN    smart-plug-automation-host-ready     PASS  PASS  PASS    PASS    WARN    PASS       1.68 x
```

"Worst start" is the highest starting current as a multiple of the breaker rating. The four use different amplifiers and circuits, so do not read it as a ranking.

### One strip, by hand

The preset assumes that the amplifiers have **soft power buttons and stay off** when the strip gets power. Then the strip can go on first, and you press the
buttons at the end.

If your amplifiers have mechanical switches that stay closed, the switch of the strip starts everything at once, and the amplifiers are on 30 s before the host
is ready:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --power-on sub:0 --power-on main:0 | sed -n '/^1\./,/^2\./p;/^STATUS/p'
1. Power-up order: FAIL
        At  Device              Role            Ready at   Running  Starting
       0 s  host                host_dsp            30 s     0.2 A     2.1 A
       0 s  sub                 active_sub           0 s     1.0 A     8.2 A
       0 s  main                main_amp             0 s     2.4 A    23.8 A
       2 s  usb_dac             usb_dac              4 s     0.1 A     1.4 A
       4 s  mixer               preamp_mixer         5 s     0.2 A     2.1 A
  [FAIL] AMP_ON_BEFORE_UPSTREAM_READY: sub goes on at 0 s, but host is only ready at 30 s, usb_dac
    is only ready at 4 s, mixer is only ready at 5 s. Its thump goes to the loudspeakers.
  [FAIL] AMP_ON_BEFORE_UPSTREAM_READY: main goes on at 0 s, but host is only ready at 30 s, usb_dac
    is only ready at 4 s, mixer is only ready at 5 s. Its thump goes to the loudspeakers.

2. Power-down order: PASS
STATUS: FAIL
```

So use the switches of the devices and not the one of the strip. Such an amplifier also comes back by itself after an outage: describe it with
`--restore-policy on`. Label the switches with numbers, 1 to 6 for on, and read them backwards for off.

### Sequenced rack PDU

A power sequencer switches its outlets one after the other and reverses the order for off. Two settings matter:

- **The step before the first amplifier has to cover the whole boot of the host**, plus the settling time. The preset waits until 36 s because the host needs
  30 s. If the sequencer cannot wait that long, leave the host on all the time and sequence the rest.
- **What it does when power returns.** Some start their sequence again by themselves, some stay off. The preset stays off.

A software update can make one boot much longer. A sequencer that only counts seconds does not notice.

### 12 V trigger and relay chain

The host raises a 12 V line when CamillaDSP runs. Delay relays or the trigger inputs of the amplifiers then switch on one amplifier after the other.

**The trigger has to mean "the DSP runs"** and not "the host has power". The 5 V of a USB port or a power supply on the same strip is there at once, long before
the system has booted. Let a service raise the line after it has checked that CamillaDSP runs.

For switching off, the same line has to fall **first**, while the DSP still runs. The relay chain then has to finish before the host and the DAC lose power. If the
host crashes, the line should fall too, so choose a relay that is open without a signal.

### Smart plugs and automation

A plug for each amplifier works well with a [Home Assistant automation](home-assistant-and-webhooks.md), if you respect three things:

- **Wait for a state, not for a time.** Switch on the amplifiers when the host reports that it is ready.
- **Do not go on after a failed step.** If an amplifier plug does not confirm "off", the DAC stays on.
- **Set what each plug does after an outage.** See [After a power outage](#after-a-power-outage). This is why the preset is only a `WARN`.

Garage Audio does not switch any plugs. The automation is yours to write and to test.

## Why it thumps

An amplifier makes everything at its input louder, music or not. A thump is a jump of the voltage at that input, or inside the amplifier itself.

**Off in the wrong order.** When a USB DAC loses power, its supply voltages collapse. Its output may not glide to zero, but jump.
A host that shuts down can cause the same, because it stops the USB clock or takes away the USB power of the DAC. A DAC with a good mute relay stays quiet, and
many have none. If an amplifier is still on, it passes the jump on at full gain.

**On in the wrong order.** While the host boots, the DAC gets power, is recognized, reset and opened, and its clock starts. Each step can click. An amplifier that
is already on plays all of them. It is also ready for whatever comes out first, and that may be music at full level.

**Why tweeters die first.** A woofer moves visibly and usually survives. A tweeter has a tiny voice coil that can burn or tear in an instant. In a passive
speaker, the crossover keeps the slow part of a thump away from it. In an [active rig](active-biamp-guide.md) the tweeter is connected straight to its amplifier,
perhaps with one capacitor in between.

**Why the DSP cannot help.** The crossover, the limiter and the mute work on numbers before the DAC. The jump happens in the analog output behind them. Only the
order of switching, or a relay between the DAC and the speaker, keeps it away.

### The DAC goes off too early: FAIL

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset manual-early-dac-off-thump; echo "exit status: $?"
Power sequence

Preset: manual-early-dac-off-thump
  Switched off by hand in the wrong order: the DAC goes off while the amplifiers still play its
  thump.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

1. Power-up order: PASS
        At  Device              Role            Ready at   Running  Starting
       0 s  host                host_dsp            30 s     0.2 A     2.1 A
       2 s  usb_dac             usb_dac              4 s     0.1 A     1.4 A
       4 s  mixer               preamp_mixer         5 s     0.2 A     2.1 A
      40 s  sub                 active_sub          40 s     1.0 A     8.2 A
      43 s  main                main_amp            43 s     2.4 A    23.8 A
  [PASS] POWER_UP_ORDER_OK: Every upstream device is ready before the first amplifier goes on.

2. Power-down order: FAIL
        At  Device              Role
       1 s  usb_dac             usb_dac
       5 s  main                main_amp
       8 s  sub                 active_sub
      12 s  mixer               preamp_mixer
      20 s  host                host_dsp
  [FAIL] UPSTREAM_OFF_WHILE_AMP_ON: usb_dac goes off at 1 s while sub, main are still on. Its thump
    goes to the loudspeakers.
  [WARN] POWER_DOWN_ORDER: usb_dac (usb_dac) goes off before mixer (preamp_mixer).

3. Settling and discharge delays: FAIL
  Settling          10 s (passes from 3 s, fails below 1 s)
  Discharge         -7 s (passes from 2 s, fails below 0 s)
  Amplifier step    3 s at least
  [PASS] SETTLE_OK: sub goes on 10 s after host is ready.
  [FAIL] DISCHARGE_NEGATIVE: usb_dac goes off 7 s before sub, so the amplifier is still on.

4. Starting current and staggering: PASS
  Circuit           15 A at 120 V; warns above 45 A, fails above 75 A
  Start at 0 s      2.1 A = 2.1 A starting + 0.0 A running, 0.14 times the rating: host
  Start at 2 s      1.6 A = 1.4 A starting + 0.2 A running, 0.11 times the rating: usb_dac
  Start at 4 s      2.4 A = 2.1 A starting + 0.3 A running, 0.16 times the rating: mixer
  Start at 40 s     8.8 A = 8.2 A starting + 0.6 A running, 0.58 times the rating: sub
  Start at 43 s     25.4 A = 23.8 A starting + 1.6 A running, 1.69 times the rating: main
  [PASS] INRUSH_OK: The worst start is at 43 s with about 25.4 A, 1.7 times the 15 A of the breaker.
  [PASS] RUNNING_LOAD_OK: Everything together draws 4.0 A of 15 A.
  [PASS] LASTING_LOAD_OK: The load stays within 12 A (80 % of the breaker, NEC).

5. After a power outage: PASS
  Restore policy    off, host-ready 12 V trigger no
  All at once       37.6 A, 2.50 times the rating, if nothing held a device back
  [PASS] RESTORE_OFF: Everything stays off after an outage until somebody starts the sequence.

6. Limiter, play cap and boot mute: PASS
  Settings          limiter -1 dBFS, play cap 240 min, boot mute or soft ramp yes
  [PASS] LIMITER_AND_PLAY_CAP_OK: The limiter ceiling of -1 dBFS is within -12 to -0.1 dBFS, and 240
    min is within the play cap of 240 min.
  [PASS] BOOT_MUTE_OK: The DSP starts muted or with a soft ramp.

Recommendations:
  - Switch off every amplifier first, then wait 2 s or more.
  - Switch off in the order tweeter_amp, main_amp, active_sub, preamp_mixer, usb_dac, host_dsp.
  - Leave 2 s or more between the last amplifier and the first upstream device that goes off.

Recommended sequence (not applied), device:seconds:
  On                host:0, usb_dac:2, mixer:4, sub:35, main:38
  Off               main:0, sub:2, mixer:7, usb_dac:9, host:11
  Worst start       1.69 times the rating

Read-only: nothing was switched or changed. These are planning figures, not an electrical
inspection. Turn the volume down before you try a new order, never lift a safety earth, never fit a
larger breaker, and leave mains wiring to an electrician.

STATUS: FAIL
exit status: 1
```

The DAC goes off after 1 s, the last amplifier after 8 s. That is a discharge time of **-7 s**. The report ends with a sequence that would pass. In this example,
one option is enough to get rid of every `FAIL`. It moves the power-off of the mixer, the DAC and the host together:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset manual-early-dac-off-thump --amp-discharge-s 5 | sed -n '/^Overrides/,/^1\./p;/^2\./,/^4\./p;/^STATUS/p'
Overrides:
  --amp-discharge-s 5
  Note: --amp-discharge-s moves the power-off of every upstream device by +12 s.

1. Power-up order: PASS
2. Power-down order: WARN
        At  Device              Role
       5 s  main                main_amp
       8 s  sub                 active_sub
      13 s  usb_dac             usb_dac
      24 s  mixer               preamp_mixer
      32 s  host                host_dsp
  [WARN] POWER_DOWN_ORDER: usb_dac (usb_dac) goes off before mixer (preamp_mixer).

3. Settling and discharge delays: PASS
  Settling          10 s (passes from 3 s, fails below 1 s)
  Discharge         5 s (passes from 2 s, fails below 0 s)
  Amplifier step    3 s at least
  [PASS] SETTLE_OK: sub goes on 10 s after host is ready.
  [PASS] DISCHARGE_OK: usb_dac goes off 5 s after sub.

4. Starting current and staggering: PASS
STATUS: WARN
```

The `WARN` that is left is the order of the DAC and the mixer. It is a smaller fault, because all amplifiers are off by then.

### The amplifiers go on too early: FAIL

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset amp-before-dac-ready | sed -n '/^1\./,/^2\./p;/^3\./,/^4\./p;/^Recommendations/,/^$/p;/^STATUS/p'
1. Power-up order: FAIL
        At  Device              Role            Ready at   Running  Starting
       0 s  host                host_dsp            30 s     0.2 A     2.1 A
       2 s  usb_dac             usb_dac              4 s     0.1 A     1.4 A
       4 s  mixer               preamp_mixer         5 s     0.2 A     2.1 A
      10 s  sub                 active_sub          10 s     1.0 A     8.2 A
      13 s  main                main_amp            13 s     2.4 A    23.8 A
  [FAIL] AMP_ON_BEFORE_UPSTREAM_READY: sub goes on at 10 s, but host is only ready at 30 s. Its
    thump goes to the loudspeakers.
  [FAIL] AMP_ON_BEFORE_UPSTREAM_READY: main goes on at 13 s, but host is only ready at 30 s. Its
    thump goes to the loudspeakers.

2. Power-down order: PASS
3. Settling and discharge delays: FAIL
  Settling          -20 s (passes from 3 s, fails below 1 s)
  Discharge         11 s (passes from 2 s, fails below 0 s)
  Amplifier step    3 s at least
  [FAIL] SETTLE_TOO_SHORT: sub goes on 20 s before host is ready; less than 1 s is no time to
    settle.
  [PASS] DISCHARGE_OK: mixer goes off 11 s after sub.

4. Starting current and staggering: PASS
Recommendations:
  - Switch on every amplifier at 33 s or later.
  - Leave 3 s or more between the last upstream device that gets ready and the first amplifier.

STATUS: FAIL
```

The DAC itself is ready after 4 s here. The **host** is the slow one, and until it runs, nobody knows what the DAC will do next.

## The order and the delays

```text
 ON    host_dsp -> usb_dac -> preamp_mixer --[ ready, then 3 s or more ]--> active_sub -> main_amp -> tweeter_amp
                                                                                  2 to 3 s between amplifiers

 OFF   tweeter_amp -> main_amp -> active_sub --[ 2 s or more ]--> preamp_mixer -> usb_dac -> host_dsp
```

| Role | What it is | When it counts as ready |
|---|---|---|
| `host_dsp` | The computer with CamillaDSP | When CamillaDSP runs, 30 s in the presets |
| `usb_dac` | The converter | A few seconds after it gets power |
| `preamp_mixer` | Anything analog between DAC and amplifiers | About a second |
| `active_sub` | A powered subwoofer | Amplifiers count from the moment they go on |
| `main_amp` | Full-range, or the woofers of an active rig | |
| `tweeter_amp` | The tweeters of an active rig. Last on, first off | |

There is a seventh role, `other_load`, for a workshop machine on the same circuit. No preset has one, and there is no option to add one.

**How strictly the order is judged.** An amplifier that is on while something upstream is not ready, or goes off, is a `FAIL`. A wrong order among the
upstream devices, or among the amplifiers, is only a `WARN`.

> **Other pages differ in details, and that is fine.** The [power advisor](../power-grounding-advisor.md#switching-order) starts subwoofers after the other
> amplifiers and suggests longer waits, and the [wiring guide](hardware-wiring-and-safety.md#3-power-up-amplifiers-last) switches on the DAC before the host. All
> agree on what prevents the thump: amplifiers last on and first off. Choose one order, write it on the rack, and keep it.

### The limits

| Delay | From | To | `PASS` | `WARN` | `FAIL` |
|---|---|---|---|---|---|
| **Settling** | The last upstream device is ready | The first amplifier goes on | 3 s or more | 1 s up to 3 s | Less than 1 s |
| **Discharge** | The last amplifier goes off | The first upstream device goes off | 2 s or more | 0 s up to 2 s | Below 0 s |

- **Settling** gives the DAC time to lock its clock, and coupling capacitors time to charge.
- **Discharge** is for the amplifier. After "off", its supply capacitors can keep it playing for a moment, and its output relay can still be closed.

These are rules of thumb, not a standard. If an amplifier plays on for 5 s after you switch it off, wait longer than 5 s, whatever the script says.

### Settling is a little short: WARN

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset short-dac-settle | sed -n '/^3\./,/^4\./p;/^Recommendations/,/Worst start/p;/^STATUS/p'
3. Settling and discharge delays: WARN
  Settling          2 s (passes from 3 s, fails below 1 s)
  Discharge         11 s (passes from 2 s, fails below 0 s)
  Amplifier step    3 s at least
  [WARN] SETTLE_SHORT: sub goes on 2 s after host is ready; 3 s or more is safe for slow outputs.
  [PASS] DISCHARGE_OK: mixer goes off 11 s after sub.

4. Starting current and staggering: PASS
Recommendations:
  - Leave 3 s or more between the last upstream device that gets ready and the first amplifier.

Recommended sequence (not applied), device:seconds:
  On                host:0, usb_dac:2, mixer:4, sub:35, main:38
  Off               main:0, sub:2, mixer:7, usb_dac:9, host:11
  Worst start       1.69 times the rating
STATUS: WARN
```

Give the amplifiers 5 s instead. `--dac-settle-s` moves all of them together:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset short-dac-settle --dac-settle-s 5 | sed -n '/^Overrides/,/^1\./p;/^3\./,/^4\./p;/^STATUS/p'
Overrides:
  --dac-settle-s 5
  Note: --dac-settle-s moves the power-on of every amplifier by +3 s.

1. Power-up order: PASS
3. Settling and discharge delays: PASS
  Settling          5 s (passes from 3 s, fails below 1 s)
  Discharge         11 s (passes from 2 s, fails below 0 s)
  Amplifier step    3 s at least
  [PASS] SETTLE_OK: sub goes on 5 s after host is ready.
  [PASS] DISCHARGE_OK: mixer goes off 11 s after sub.

4. Starting current and staggering: PASS
STATUS: PASS
```

**Measure your own boot time** a few times with a stopwatch, take the slowest, and enter it. With a host that needs 45 s, the default sequence is no longer good:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --host-boot-s 45 | grep -A1 -E 'FAIL\]|^STATUS'
  [FAIL] AMP_ON_BEFORE_UPSTREAM_READY: sub goes on at 40 s, but host is only ready at 45 s. Its
    thump goes to the loudspeakers.
  [FAIL] AMP_ON_BEFORE_UPSTREAM_READY: main goes on at 43 s, but host is only ready at 45 s. Its
    thump goes to the loudspeakers.
--
  [FAIL] SETTLE_TOO_SHORT: sub goes on 5 s before host is ready; less than 1 s is no time to settle.
  [PASS] DISCHARGE_OK: mixer goes off 11 s after sub.
--
STATUS: FAIL
```

## Stagger the amplifiers

The supply of a class AB amplifier is a large transformer with large, empty capacitors. In the first moment after "on" it draws many times its running current.
This is the **inrush**. It is over in a fraction of a second. One such start is usually no problem. Four in the same moment can trip the breaker, although the
rig draws only 7.4 A afterwards.

The verifier estimates it like this:

```text
running current  = watts / (volts * power factor)
starting current = running current * inrush multiplier
current at start = starting current of all that start together + running current of all that is already on
```

| Limit | Value | On 15 A | On 20 A |
|---|---|---|---|
| Devices start together | Less than **1.5 s** apart | | |
| `WARN` | Above **3 times** the breaker rating | Above 45 A | Above 60 A |
| `FAIL` | Above **5 times** the breaker rating | Above 75 A | Above 100 A |
| Recommended step between amplifiers | **2 to 3 s** | | |

The rule of the [power guide](power-and-rack-safety.md#circuit-dedicated-or-shared) applies as well: what runs for hours stays below 80 % of the breaker, 12 A of 15.

### Four at once on 15 A: WARN

Two class AB amplifiers and two powered subwoofers, all on one switch:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset dual-class-ab-subs-15a-simultaneous | sed -n '/^4\./,/^5\./p;/^Recommendations/,/Worst start/p;/^STATUS/p'
4. Starting current and staggering: WARN
  Circuit           15 A at 120 V; warns above 45 A, fails above 75 A
  Start at 0 s      2.1 A = 2.1 A starting + 0.0 A running, 0.14 times the rating: host
  Start at 2 s      1.6 A = 1.4 A starting + 0.2 A running, 0.11 times the rating: usb_dac
  Start at 4 s      2.4 A = 2.1 A starting + 0.3 A running, 0.16 times the rating: mixer
  Start at 40 s     64.6 A = 64.0 A starting + 0.6 A running, 4.31 times the rating: sub_left,
                    sub_right, main_low, main_high
  [WARN] INRUSH_BREAKER_RISK: At 40 s sub_left, sub_right, main_low, main_high start together: about
    64.6 A, 4.3 times the 15 A of the breaker. The breaker may trip.
  [PASS] RUNNING_LOAD_OK: Everything together draws 7.4 A of 15 A.
  [PASS] LASTING_LOAD_OK: The load stays within 12 A (80 % of the breaker, NEC).

5. After a power outage: PASS
Recommendations:
  - Switch the amplifiers on one by one, 2 to 3 s apart, with a sequencer or delay relays.

Recommended sequence (not applied), device:seconds:
  On                host:0, usb_dac:2, mixer:4, sub_left:35, sub_right:38, main_low:41, main_high:44
  Off               main_high:0, main_low:2, sub_right:4, sub_left:6, mixer:11, usb_dac:13, host:15
  Worst start       1.92 times the rating
STATUS: WARN
```

With larger amplifiers the same mistake is a `FAIL`:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset dual-class-ab-subs-15a-simultaneous --watts main_low:300 --watts main_high:300 | grep -A1 -E 'INRUSH_BREAKER|^STATUS'
  [FAIL] INRUSH_BREAKER_RISK: At 40 s sub_left, sub_right, main_low, main_high start together: about
    88.4 A, 5.9 times the 15 A of the breaker. The breaker is likely to trip.
--
STATUS: FAIL
```

### The same rig in steps of 2.5 s: PASS

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset dual-class-ab-subs-15a-simultaneous --stagger-s 2.5 | sed -n '/^Overrides/,/^1\./p;/^4\./,/^5\./p;/^STATUS/p'
Overrides:
  --stagger-s 2.5
  Note: --stagger-s switches the amplifiers on at 40 s (sub_left), 42.5 s (sub_right), 45 s
    (main_low), 47.5 s (main_high).

1. Power-up order: PASS
4. Starting current and staggering: PASS
  Circuit           15 A at 120 V; warns above 45 A, fails above 75 A
  Start at 0 s      2.1 A = 2.1 A starting + 0.0 A running, 0.14 times the rating: host
  Start at 2 s      1.6 A = 1.4 A starting + 0.2 A running, 0.11 times the rating: usb_dac
  Start at 4 s      2.4 A = 2.1 A starting + 0.3 A running, 0.16 times the rating: mixer
  Start at 40 s     8.8 A = 8.2 A starting + 0.6 A running, 0.58 times the rating: sub_left
  Start at 42.5 s   9.8 A = 8.2 A starting + 1.6 A running, 0.65 times the rating: sub_right
  Start at 45 s     26.4 A = 23.8 A starting + 2.6 A running, 1.76 times the rating: main_low
  Start at 47.5 s   28.8 A = 23.8 A starting + 5.0 A running, 1.92 times the rating: main_high
  [PASS] INRUSH_OK: The worst start is at 47.5 s with about 28.8 A, 1.9 times the 15 A of the
    breaker.
  [PASS] RUNNING_LOAD_OK: Everything together draws 7.4 A of 15 A.
  [PASS] LASTING_LOAD_OK: The load stays within 12 A (80 % of the breaker, NEC).

5. After a power outage: PASS
STATUS: PASS
```

The worst start falls from 64.6 A to 28.8 A, on the same circuit and with the same amplifiers. A step that is too short does not help enough, because the two large
amplifiers still overlap:

```console
$ for s in 0 1 1.5 2.5; do echo "step $s s"; python3 examples/amp-sequencing/verify_power_sequence.py --preset dual-class-ab-subs-15a-simultaneous --stagger-s $s --json | grep worst_multiple | head -n 1; done
step 0 s
      "worst_multiple": 4.305667,
step 1 s
      "worst_multiple": 3.348467,
step 1.5 s
      "worst_multiple": 1.919867,
step 2.5 s
      "worst_multiple": 1.919867,
```

1.5 s is only the edge of the model. Relays are not exact and real supplies charge at their own speed, so plan 2 to 3 s.

**How to do it on a 15 A garage circuit:**

1. Put nothing else on the circuit. A compressor or a saw has [its own starting current](amp-rack-thermal-and-power-guide.md#one-breaker-one-saw).
2. Start the smaller loads first, here the subwoofers, and the large class AB amplifiers one by one after them.
3. Use a sequencer, delay relays or the soft-start function of the amplifier. Two switches and a slow count to three work too.
4. If **one** amplifier alone trips the breaker, staggering cannot help. It needs its own circuit or a proper soft starter. Ask an electrician.

### 20 A and 230 V

The same four amplifiers, all at once, on other circuits:

```console
$ for c in us_15a_120v us_20a_120v eu_16a_230v uk_13a_230v; do echo "$c"; python3 examples/amp-sequencing/verify_power_sequence.py --preset dual-class-ab-subs-15a-simultaneous --circuit $c | grep -E '^  Circuit|^STATUS'; python3 examples/amp-sequencing/verify_power_sequence.py --preset dual-class-ab-subs-15a-simultaneous --circuit $c --json | grep worst_multiple | head -n 1; done
us_15a_120v
  Circuit           15 A at 120 V; warns above 45 A, fails above 75 A
STATUS: WARN
      "worst_multiple": 4.305667,
us_20a_120v
  Circuit           20 A at 120 V; warns above 60 A, fails above 100 A
STATUS: WARN
      "worst_multiple": 3.22925,
eu_16a_230v
  Circuit           16 A at 230 V; warns above 48 A, fails above 80 A
STATUS: PASS
      "worst_multiple": 2.106,
uk_13a_230v
  Circuit           13 A at 230 V; warns above 39 A, fails above 65 A
STATUS: PASS
      "worst_multiple": 2.592,
```

- **20 A at 120 V** gives more room, but not enough for four at once. It has to be a real 20 A circuit with 12 AWG copper. A 20 A breaker on the 14 AWG wire of a
  15 A circuit is a fire risk and never the cure.
- **At 230 V** the same power needs about half the current, so the model passes. Stagger anyway. Real inrush depends on the wire and the transformer, and a
  large toroidal transformer is known for tripping breakers in Europe too. The type of the breaker matters as well: a type B trips at once from 3 to 5 times its
  rating, a type C only from 5 to 10 times. Changing the type is a decision for an electrician.
- **In the United Kingdom**, `uk_13a_230v` stands for one plug with a 13 A fuse. A fuse reacts differently from a breaker, so take that result as a rough hint.

## After a power outage

Many smart plugs have a setting for what they do when the mains come back. It has names such as "power-on state" or "restore mode", and usually three values:

| `--restore-policy` | The plug | Verdict without a trigger | Behind a host-ready trigger |
|---|---|---|---|
| `off` | Stays off | `PASS` | `PASS` |
| `last` | Returns to the state before the outage | `WARN` | `WARN` |
| `on` | Goes on | **`FAIL`** | `WARN` |

**Why `on` is dangerous.** Your sequence lives in the automation, and after an outage the automation is not running yet. The plugs do not wait for it. All
amplifiers go on in the same second as the Linux host, which then boots for half a minute, resets the USB bus and opens the DAC. Every click of that goes to the
speakers, in an empty garage. All starting currents also come at the same moment, so the breaker may trip as well.

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset post-outage-restore-on-smart-plugs; echo "exit status: $?"
Power sequence

Preset: post-outage-restore-on-smart-plugs
  A staggered start on normal days, but the smart plugs restore to on: after an outage everything
  returns at once, while the host boots.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

1. Power-up order: PASS
        At  Device              Role            Ready at   Running  Starting
       0 s  host                host_dsp            30 s     0.2 A     2.1 A
       2 s  usb_dac             usb_dac              4 s     0.1 A     1.4 A
       4 s  mixer               preamp_mixer         5 s     0.2 A     2.1 A
      36 s  sub_left            active_sub          36 s     1.0 A     8.2 A
      39 s  sub_right           active_sub          39 s     1.0 A     8.2 A
      42 s  main_low            main_amp            42 s     2.4 A    23.8 A
      45 s  main_high           main_amp            45 s     2.4 A    23.8 A
  [PASS] POWER_UP_ORDER_OK: Every upstream device is ready before the first amplifier goes on.

2. Power-down order: PASS
        At  Device              Role
       0 s  main_high           main_amp
       2 s  main_low            main_amp
       4 s  sub_right           active_sub
       6 s  sub_left            active_sub
      14 s  mixer               preamp_mixer
      16 s  usb_dac             usb_dac
      20 s  host                host_dsp
  [PASS] POWER_DOWN_ORDER_OK: Every amplifier is off before the first upstream device goes off.

3. Settling and discharge delays: PASS
  Settling          6 s (passes from 3 s, fails below 1 s)
  Discharge         8 s (passes from 2 s, fails below 0 s)
  Amplifier step    3 s at least
  [PASS] SETTLE_OK: sub_left goes on 6 s after host is ready.
  [PASS] DISCHARGE_OK: mixer goes off 8 s after sub_left.

4. Starting current and staggering: PASS
  Circuit           15 A at 120 V; warns above 45 A, fails above 75 A
  Start at 0 s      2.1 A = 2.1 A starting + 0.0 A running, 0.14 times the rating: host
  Start at 2 s      1.6 A = 1.4 A starting + 0.2 A running, 0.11 times the rating: usb_dac
  Start at 4 s      2.4 A = 2.1 A starting + 0.3 A running, 0.16 times the rating: mixer
  Start at 36 s     8.8 A = 8.2 A starting + 0.6 A running, 0.58 times the rating: sub_left
  Start at 39 s     9.8 A = 8.2 A starting + 1.6 A running, 0.65 times the rating: sub_right
  Start at 42 s     26.4 A = 23.8 A starting + 2.6 A running, 1.76 times the rating: main_low
  Start at 45 s     28.8 A = 23.8 A starting + 5.0 A running, 1.92 times the rating: main_high
  [PASS] INRUSH_OK: The worst start is at 45 s with about 28.8 A, 1.9 times the 15 A of the breaker.
  [PASS] RUNNING_LOAD_OK: Everything together draws 7.4 A of 15 A.
  [PASS] LASTING_LOAD_OK: The load stays within 12 A (80 % of the breaker, NEC).

5. After a power outage: FAIL
  Restore policy    on, host-ready 12 V trigger no
  All at once       69.6 A, 4.64 times the rating, if nothing held a device back
  [FAIL] RESTORE_ON_AMPS_WITH_HOST: The amplifiers return at the same moment as the host, which
    still boots. Every click of its start goes to the loudspeakers.
  [WARN] OUTAGE_INRUSH_BREAKER_RISK: host, usb_dac, mixer, sub_left, sub_right, main_low, main_high
    can return at once: about 69.6 A, 4.6 times the 15 A of the breaker. The breaker may trip.

6. Limiter, play cap and boot mute: PASS
  Settings          limiter -1 dBFS, play cap 240 min, boot mute or soft ramp yes
  [PASS] LIMITER_AND_PLAY_CAP_OK: The limiter ceiling of -1 dBFS is within -12 to -0.1 dBFS, and 240
    min is within the play cap of 240 min.
  [PASS] BOOT_MUTE_OK: The DSP starts muted or with a soft ramp.

Recommendations:
  - Set the power-loss state of every amplifier plug to off, or hold the amplifiers with a 12 V
    trigger that the host raises when it is ready.
  - Let the plugs stay off, and start with the sequence.

Recommended sequence (not applied), device:seconds:
  On                host:0, usb_dac:2, mixer:4, sub_left:35, sub_right:38, main_low:41, main_high:44
  Off               main_high:0, main_low:2, sub_right:4, sub_left:6, mixer:11, usb_dac:13, host:15
  Worst start       1.92 times the rating

Read-only: nothing was switched or changed. These are planning figures, not an electrical
inspection. Turn the volume down before you try a new order, never lift a safety earth, never fit a
larger breaker, and leave mains wiring to an electrician.

STATUS: FAIL
exit status: 1
```

Checks 1 to 4 all pass: **the normal evening is perfect, and the rig is still a `FAIL`.** This is why you do not notice the problem until the first outage.

`last` is no real improvement. If the outage comes while music plays, the last state is "on".

### The safe alternatives

**1. Amplifier plugs stay off.** This is the simplest and the best one. The host may come back by itself, and the amplifiers wait for a person or for the normal
sequence:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset post-outage-restore-on-smart-plugs --restore-policy off | sed -n '/^5\./,/^6\./p;/^STATUS/p'
5. After a power outage: PASS
  Restore policy    off, host-ready 12 V trigger no
  All at once       69.6 A, 4.64 times the rating, if nothing held a device back
  [PASS] RESTORE_OFF: Everything stays off after an outage until somebody starts the sequence.

6. Limiter, play cap and boot mute: PASS
STATUS: PASS
```

**2. A 12 V trigger from the running host.** The plugs may return to on, but a relay holds the amplifiers until the host says that it is ready:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset post-outage-restore-on-smart-plugs --host-ready-trigger yes | sed -n '/^5\./,/^6\./p;/^Recommendations/,/^$/p;/^STATUS/p'
5. After a power outage: WARN
  Restore policy    on, host-ready 12 V trigger yes
  All at once       69.6 A, 4.64 times the rating, if nothing held a device back
  [WARN] RESTORE_ON_BEHIND_TRIGGER: The plugs return to on, and only the 12 V trigger holds the
    amplifiers until the host is ready.
  [PASS] OUTAGE_INRUSH_OK: host, usb_dac, mixer can return at once: about 5.6 A, 0.4 times the 15 A
    of the breaker.

6. Limiter, play cap and boot mute: PASS
Recommendations:
  - Set the amplifier plugs to off as well, and test the trigger by pulling the plug of the host.

STATUS: WARN
```

It stays a `WARN`, because one stuck relay or one wrong line in a service brings the old problem back. **Do both**: plugs off, and the trigger.

The verifier has one restore policy for the whole rack. If your plugs differ, enter the worst one of the **amplifier** plugs.

### Test it before the next storm

Cutting the power takes the DAC and the amplifiers down together, so **the test itself can thump**. Do it without speakers, and watch the lights of the amplifiers.

1. Everything off. Disconnect the speaker cables at the amplifiers, and keep the bare ends apart. Leave a tube amplifier out of the test: it needs its load.
2. Start the rack in the right order. Do not play anything.
3. Cut the power to everything at once at the strip. Unplug a sequencer at the wall, because its button runs the normal sequence. Wait 30 s, then give it power
   again.
4. No amplifier may come on. With a trigger: none before CamillaDSP runs.
5. Everything off in the right order. Connect the speakers again.

A small [UPS for the host and the DAC](power-and-rack-safety.md#ups-sizing-an-example-estimate) also helps with short dips, in which a DAC can restart
while the amplifiers survive on their capacitors: the amplifiers go off first, and everything
upstream stays on. It does not replace the setting of the plugs.

## DSP safety

The sixth check looks at three things on the host. They do not replace the order of switching.

| Setting | Allowed | Outside of it |
|---|---|---|
| Limiter ceiling | **-12.0 to -0.1 dBFS** | Refused, exit status 2 |
| Play cap | **1 to 240 min**, which is 4 hours | Refused, exit status 2 |
| Boot mute or soft ramp | Yes | `WARN` |

- **The limiter** is the last step on every output. It limits what the DSP sends out, and knows nothing of a thump that the DAC makes behind it. How to choose the
  ceiling is in [gain staging and the limiter](gain-staging-and-limiter-guide.md).
- **The play cap** stops a forgotten party. It ends the playback and does not switch off an amplifier.
- **Boot mute** means that CamillaDSP starts silent and the volume goes up with a ramp. It protects you from full-level music at the start, for example when a
  streaming session resumes by itself. It does not silence the analog output of the DAC.

> **If you use the Garage Audio stack**, all three are there: the [limiter and the 4-hour cap](safety-invariants.md#the-table) are enforced, and in hardware mode
> CamillaDSP [starts muted](../design/architecture.md#3-audio-path) and is unmuted with a 400 ms ramp. If you run your own CamillaDSP, start it
> with `--gain=-90 --mute`, and set `volume_ramp_time` in `devices`, in milliseconds. Then unmute it when everything runs.

Without the mute:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset no-boot-mute-policy | sed -n '/^6\./,/^$/p;/^Recommendations/,/^$/p;/^STATUS/p'
6. Limiter, play cap and boot mute: WARN
  Settings          limiter -1 dBFS, play cap 240 min, boot mute or soft ramp no
  [PASS] LIMITER_AND_PLAY_CAP_OK: The limiter ceiling of -1 dBFS is within -12 to -0.1 dBFS, and 240
    min is within the play cap of 240 min.
  [WARN] BOOT_MUTE_MISSING: The DSP starts at full level. The order of switching is the only
    protection from a thump or a loud start.

Recommendations:
  - Start CamillaDSP muted, and raise the volume with a ramp when it runs.

STATUS: WARN
```

## The ten presets

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --list-presets; echo "exit status: $?"
The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.
  single-strip-hand-sequenced [PASS] (default): Everything on one strip and switched by hand. The
      amplifiers have soft power buttons and stay off after an outage.
  sequenced-rack-pdu [PASS]: A rack sequencer on a 20 A circuit switches a tri-amped rig in steps of
      3 s and stays off after an outage.
  12v-trigger-relay-chain [PASS]: The host raises a 12 V trigger when CamillaDSP runs, and delay
      relays switch on class-D amplifiers one by one. Europe, 16 A at 230 V.
  smart-plug-automation-host-ready [WARN]: Smart plugs that restore to on, but the amplifiers wait
      for a trigger of the host. The recovery depends on this trigger alone.
  manual-early-dac-off-thump [FAIL]: Switched off by hand in the wrong order: the DAC goes off while
      the amplifiers still play its thump.
  amp-before-dac-ready [FAIL]: The amplifiers go on after 10 s, when the host still boots and the
      DAC has no stable clock.
  short-dac-settle [WARN]: The right order, but the first amplifier goes on only 2 s after the host
      is ready.
  dual-class-ab-subs-15a-simultaneous [WARN]: Two class-AB amplifiers and two powered subwoofers go
      on at the same moment on one 15 A circuit.
  post-outage-restore-on-smart-plugs [FAIL]: A staggered start on normal days, but the smart plugs
      restore to on: after an outage everything returns at once, while the host boots.
  no-boot-mute-policy [WARN]: The right order, but CamillaDSP starts at full level without a mute or
      a ramp.
exit status: 0
```

The list always exits with 0. `--all` judges every preset, and the worst one decides. Exit status 1 is right here: three of the presets are broken on purpose.

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --all; echo "exit status: $?"
Power sequences of all presets

The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

Status  Preset                               Up    Down  Delays  Inrush  Outage  DSP   Worst start
PASS    single-strip-hand-sequenced          PASS  PASS  PASS    PASS    PASS    PASS       1.69 x
PASS    sequenced-rack-pdu                   PASS  PASS  PASS    PASS    PASS    PASS       1.27 x
PASS    12v-trigger-relay-chain              PASS  PASS  PASS    PASS    PASS    PASS       0.29 x
WARN    smart-plug-automation-host-ready     PASS  PASS  PASS    PASS    WARN    PASS       1.68 x
FAIL    manual-early-dac-off-thump           PASS  FAIL  FAIL    PASS    PASS    PASS       1.69 x
FAIL    amp-before-dac-ready                 FAIL  PASS  FAIL    PASS    PASS    PASS       1.69 x
WARN    short-dac-settle                     PASS  PASS  WARN    PASS    PASS    PASS       1.69 x
WARN    dual-class-ab-subs-15a-simultaneous  PASS  PASS  PASS    WARN    PASS    PASS       4.31 x
FAIL    post-outage-restore-on-smart-plugs   PASS  PASS  PASS    PASS    FAIL    PASS       1.92 x
WARN    no-boot-mute-policy                  PASS  PASS  PASS    PASS    PASS    WARN       1.69 x

Read-only: nothing was switched or changed. These are planning figures, not an electrical
inspection. Turn the volume down before you try a new order, never lift a safety earth, never fit a
larger breaker, and leave mains wiring to an electrician.

WORST STATUS: FAIL
exit status: 1
```

## Your own rack

Start from the preset that is most like your rack, and replace every value that you know. Devices are named as in the report. An example on a 20 A circuit, with
a slow host and a larger main amplifier:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --circuit us_20a_120v --host-boot-s 45 --power-on sub:50 --power-on main:53 --watts main:300 --limiter-dbfs -3 --play-cap-min 180 | sed -n '/^Overrides/,/^2\./p;/^3\./,/^5\./p;/^STATUS/p'
Overrides:
  --power-on sub:50, main:53
  --host-boot-s 45
  --circuit us_20a_120v
  --watts main:300
  --limiter-dbfs -3
  --play-cap-min 180

1. Power-up order: PASS
        At  Device              Role            Ready at   Running  Starting
       0 s  host                host_dsp            45 s     0.2 A     2.1 A
       2 s  usb_dac             usb_dac              4 s     0.1 A     1.4 A
       4 s  mixer               preamp_mixer         5 s     0.2 A     2.1 A
      50 s  sub                 active_sub          50 s     1.0 A     8.2 A
      53 s  main                main_amp            53 s     3.6 A    35.7 A
  [PASS] POWER_UP_ORDER_OK: Every upstream device is ready before the first amplifier goes on.

2. Power-down order: PASS
3. Settling and discharge delays: PASS
  Settling          5 s (passes from 3 s, fails below 1 s)
  Discharge         11 s (passes from 2 s, fails below 0 s)
  Amplifier step    3 s at least
  [PASS] SETTLE_OK: sub goes on 5 s after host is ready.
  [PASS] DISCHARGE_OK: mixer goes off 11 s after sub.

4. Starting current and staggering: PASS
  Circuit           20 A at 120 V; warns above 60 A, fails above 100 A
  Start at 0 s      2.1 A = 2.1 A starting + 0.0 A running, 0.10 times the rating: host
  Start at 2 s      1.6 A = 1.4 A starting + 0.2 A running, 0.08 times the rating: usb_dac
  Start at 4 s      2.4 A = 2.1 A starting + 0.3 A running, 0.12 times the rating: mixer
  Start at 50 s     8.8 A = 8.2 A starting + 0.6 A running, 0.44 times the rating: sub
  Start at 53 s     37.3 A = 35.7 A starting + 1.6 A running, 1.86 times the rating: main
  [PASS] INRUSH_OK: The worst start is at 53 s with about 37.3 A, 1.9 times the 20 A of the breaker.
  [PASS] RUNNING_LOAD_OK: Everything together draws 5.2 A of 20 A.
  [PASS] LASTING_LOAD_OK: The load stays within 16 A (80 % of the breaker, NEC).

5. After a power outage: PASS
STATUS: PASS
```

What you leave out keeps the illustrative value of the preset.

### Options

| Group | Options | Allowed |
|---|---|---|
| Start | `--preset NAME`, `--all`, `--list-presets` | One of them. The last two take no other values |
| Output | `--json`, or `--format text` or `json` | |
| Sequence | `--power-on NAME:N`, `--power-off NAME:N` | 0 to 3600 s. Can be repeated |
| | `--host-boot-s` | 0 to 3600 s |
| | `--stagger-s` | 0 to 60 s |
| | `--dac-settle-s`, `--amp-discharge-s` | 0 to 600 s |
| Circuit | `--circuit` | `us_15a_120v`, `us_20a_120v`, `eu_16a_230v`, `uk_13a_230v` |
| | `--voltage-v`, `--breaker-amps` | 100 to 250 V; 5 to 20 A. Enter the breaker that **is** there |
| | `--watts NAME:N`, `--inrush NAME:N` | 0.1 to 10000 W; 1 to 30 times. Can be repeated |
| Outage | `--restore-policy` | `off`, `last` or `on` |
| | `--host-ready-trigger` | `yes` or `no` |
| Safety | `--limiter-dbfs` | **-12.0 to -0.1 dBFS** |
| | `--play-cap-min` | **1 to 240 min** |
| | `--boot-mute` | `yes` or `no` |

- Times for power-on count from the start of switching on, times for power-off from the start of switching off.
- `--stagger-s`, `--dac-settle-s` and `--amp-discharge-s` **move** devices, in this order and after the other options. The report says what was moved.
- You can change the devices of a preset, but not add one or give it another role. Take the preset with the right number of amplifiers.

`--help` shows everything.

### Invalid input: exit status 2

A limiter at 0 dBFS is refused, not lowered:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --limiter-dbfs 0; echo "exit status: $?"
error: --limiter-dbfs: must be a finite number from -12 to -0.1 dBFS
exit status: 2
```

So is a play time above four hours, also with `--json`:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --play-cap-min 300 --json; echo "exit status: $?"
error: --play-cap-min: must be a whole number from 1 to 240 min
exit status: 2
```

A device that the preset does not have:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --power-on amp:40; echo "exit status: $?"
error: --power-on: unknown device 'amp'; this preset has host, usb_dac, mixer, sub, main
exit status: 2
```

The line goes to standard error, and nothing to standard output. Without standard error, only the exit status is left:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --limiter-dbfs 0 2>/dev/null; echo "exit status: $?"
exit status: 2
```

### JSON for scripts

`--json` prints the same result with all inputs and figures. **This is shortened** to the first lines:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset post-outage-restore-on-smart-plugs --json | head -n 16
{
  "schema_version": 1,
  "kind": "power_sequence_verification",
  "read_only": true,
  "applied": false,
  "preset": "post-outage-restore-on-smart-plugs",
  "description": "A staggered start on normal days, but the smart plugs restore to on: after an outage everything returns at once, while the host boots.",
  "status": "FAIL",
  "exit_code": 1,
  "overrides": {},
  "inputs": {
    "voltage_v": 120.0,
    "breaker_amps": 15.0,
    "restore_policy": "on",
    "host_ready_trigger": false,
    "limiter_dbfs": -1.0,
```

The delays, also only a part of the output:

```console
$ python3 examples/amp-sequencing/verify_power_sequence.py --preset post-outage-restore-on-smart-plugs --json | sed -n '/"delays": {/,/}/p'
    "delays": {
      "upstream_ready_s": 30.0,
      "last_ready_device": "host",
      "first_amp_on_s": 36.0,
      "first_amp_on_device": "sub_left",
      "dac_settle_s": 6.0,
      "last_amp_off_s": 6.0,
      "last_amp_off_device": "sub_left",
      "first_upstream_off_s": 14.0,
      "first_upstream_off_device": "mixer",
      "amp_discharge_s": 8.0,
      "smallest_amp_step_s": 3.0
    },
```

In a pipe, `$?` belongs to the last command, so read `exit_code`. This picks a few fields:

```sh
python3 examples/amp-sequencing/verify_power_sequence.py --preset post-outage-restore-on-smart-plugs --json | python3 -c '
import json, sys
result = json.load(sys.stdin)
problems = [item["code"] for check in result["checks"].values() for item in check["findings"] if item["severity"] != "PASS"]
print(result["status"], result["exit_code"], *problems)'
```

```text
FAIL 1 RESTORE_ON_AMPS_WITH_HOST OUTAGE_INRUSH_BREAKER_RISK
```

`computed.recommended_sequence` holds the times of a sequence that keeps all limits for order and delays. It is a proposal, and `applied` is always `false`.

## Verifier Limits

A `PASS` means that the times and values you typed fit together in a simple model. It does not mean that your rack is silent, or safe.

- **It judges stated values and measures nothing.** It does not know when your host is really ready, or when a relay really closes. If you type
  `--restore-policy off` and a plug is set to on, it passes.
- **It cannot see your wiring.** A loose connection, a missing earth, an amplifier on another strip or a worn relay does not appear.
- **The presets are illustrative.** The 30 s of the host, the watts and the multipliers are typical values, not your devices.
- **Inrush is a rough estimate**: the running current times a multiplier. Real inrush depends on the transformer, the capacitors, the wire, the temperature and
  the moment in the mains cycle at which the switch closes. A soft start makes it much smaller, a large toroid larger.
- **The thresholds are rules of thumb**, not a standard: 3 s, 2 s and 1.5 s, and 3 and 5 times the rating. Breakers differ. Many in North America stand more for
  a moment, and an old or warm one may trip earlier.
- **It judges only the breaker.** Strips, smart plugs, relays, sequencers and extension cords have ratings of their own. So do fuses. It calculates no voltage
  drop; the [rack audit](power-and-rack-safety.md#run-the-audit) does.
- **It does not know whether your DAC thumps**, how loudly, or what your drivers stand. It assumes that every one can.
- **An amplifier can thump by itself**, with nothing at its input. No order cures that. It needs a repair, or a speaker relay.
- **It believes in your trigger.** It does not test whether the line means "ready", or whether it falls in time when you switch off.
- **It knows only planned switching and the return after an outage.** The moment when the power fails, short dips, a crash of the host, a pulled USB cable or
  a DAC that restarts during the music are not in the model.
- **It does not switch.** Nothing here controls a plug, a relay or a service.

It is no substitute for a careful first test at low volume, or for an electrician.

## A checklist for tonight

1. Write down every device, its role, its strip and its circuit.
2. Measure the boot time of the host until CamillaDSP runs. Take the slowest of several.
3. Run the verifier with your own values. Repair every `FAIL`, and understand every `WARN`.
4. Check that every plug has its earth pin, and that strips, plugs and relays are rated for the load.
5. Set the power-loss state of every **amplifier** plug to off. Look for mechanical switches that stay closed.
6. Set the limiter, the timer for at most 4 hours, and the boot mute.
7. Volume down, tweeters protected. Switch on in the new order and listen after every step.
8. Switch off in reverse. Wait until the amplifiers are really silent before the mixer, the DAC and the host go off.
9. Do the [outage test](#test-it-before-the-next-storm), without speakers, and see what comes back.
10. Write the order on a label and stick it on the rack.

## Run the tests

```sh
python3 -m unittest discover -s examples/amp-sequencing -p 'test_*.py'
```

They test the script, and prove nothing about your garage. The links and anchors of this page are checked with all others:

```sh
python3 -m unittest tests/docs_links.py
```

## Where next

- [Power, grounding, climate and rack safety](power-and-rack-safety.md): circuits, hum without lifting the earth, and UPS sizing
- [Garage amp rack: heat, airflow and power budget](amp-rack-thermal-and-power-guide.md): what else is on the breaker, and how hot it gets
- [Power and grounding advisor](../power-grounding-advisor.md): the load presets and formulas behind the currents
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md): the checklist before the first power-on
- [Active bi-amp crossover and tweeter protection](active-biamp-guide.md): the capacitor that stands between a thump and a tweeter
- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): how to choose the ceiling
- [Source switching and sample rate](source-switching-and-sample-rate-guide.md): clicks and blasts while everything is on
- [Home Assistant, REST and MQTT](home-assistant-and-webhooks.md): what an automation may do with Garage Audio
- [Safety invariants](safety-invariants.md): every hard limit, and whether it is live or only advice
