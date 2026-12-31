# Real-World Garage Audio Builds & Use Cases

A garage is a hard room for sound: bare concrete, equal walls, a table saw, summer heat, and neighbors who go to bed at ten. Garage Audio
is an open-source audio platform that an AI agent can operate, with the speaker-safety limits **in code and not in a prompt**.

Below are five builds, from a small 2.1 system to active horns. You can audit all of them now, with **Python 3.13 or newer, no hardware and
nothing to install**:

```sh
git clone https://github.com/blankenshipz/garage-audio
cd garage-audio
python3 examples/quickstart-audit/run_quickstart_audit.py --all
```

| Build | Persona | BOM tier | Garage acoustics problem | Key guardrails | Quickstart verdict |
|---|---|---|---|---|---|
| [1. Weekend mechanic](#1-weekend-mechanic-2-car-garage) | `weekend-mechanic-2car` | Starter, ~$150 | Square room: two modes pile up at 56.2 Hz | Cut-only EQ, limiters | **WARN**, exit 0 |
| [2. Woodshop horns](#2-woodshop-active-bi-amp-horns) | `woodshop-biamp-horns` | Pro Bi-Amp, ~$1,500 | Machine noise, and tweeters without a passive crossover | Tweeter and subsonic high-pass, limiters | **WARN**, exit 0 |
| [3. Suburban driveway](#3-suburban-driveway-quiet-hours) | `suburban-driveway-quiet-hours` | Enthusiast, ~$500 | Thin sound at 62 dB, neighbors asleep | Cut-only loudness contour, limiter | **PASS**, exit 0 |
| [4. Summer detailing bay](#4-summer-detailing-bay-ported-sub) | `summer-detailing-bay-sub` | Enthusiast / Pro, ~$500 to $1,000 | +40 °C, and a ported 15 inch sub all afternoon | Subsonic high-pass, limiter, coil temperature | **WARN**, exit 0 |
| [5. Unsafe DIY rig](#5-unsafe-diy-rig-caught-before-power-on) | `unsafe-diy-rig-caught` | Second-hand parts | Five speaker-killing mistakes at once | All five fail | **FAIL**, exit 1 |

**WARN is not a broken limit.** It means: read the guidance first. Almost every real garage has a room mode worth a warning.

> **What these builds are.** The five personas are illustrative examples, not customer stories, and their numbers are calculated, not
> measured. On real hardware, only stereo playback on one reference system has been reported to work ([status](../README.md#status)). Yours
> could be the next: [tell us about it](#build-yours-and-share-it).

## BOM tier guide

The prices are rough planning figures in USD, not quotes. They assume used parts, or things you already own, such as the computer or the
speakers. Bought new, a complete 2.1 system costs more: the
[budget 2-car blueprint](guides/garage-build-blueprints.md#budget-2-car-garage-21-shop) comes to 879 USD, with made-up but plausible prices.

| Tier | Core parts | Good for |
|---|---|---|
| **Starter, ~$150** | Small Linux host or Pi, USB DAC, compact 2.1 or desktop amplifier, entry measurement microphone | Music while you work |
| **Enthusiast, ~$500** | Dedicated DAC, multi-channel amplifier, sealed or ported sub, calibrated USB microphone (UMIK-1 class) | Real bass, and corrections you can measure |
| **Pro Bi-Amp, ~$1,500** | USB DAC with 4 to 8 channels, one amplifier channel per driver (active crossover), PA woofers, horn compression tweeters, sub | Loud or large shops, and experienced builders |

Two things to know before you order:

- **A Raspberry Pi runs the planners, not the full stack.** The Docker stack is [amd64 only](operations/porting.md#amd64-only). Take a used
  x86_64 mini-PC if you want everything.
- **The Docker stack drives at most four outputs.** Bi-amp **with** a sub needs a CamillaDSP configuration of your own, and then nothing
  enforces the limits live ([not supported](recipes/README.md#not-supported)).

More: [hardware buying guide](guides/hardware-buying-guide.md), [hardware compatibility](hardware-compatibility.md) and the
[BOM advisor](bom-advisor.md), which checks a parts list before you pay for it.

## How an agent, MCP and CamillaDSP work together

1. **You ask** in plain language, from your own MCP client or the optional [on-platform agent](agent-sdk.md) in the dashboard.
2. **MCP tools do the work.** The [ops MCP server](ops-mcp.md) plans rooms, crossovers and limiters. The
   [Garage Audio MCP server](guides/mcp.md) controls the running system.
3. **CamillaDSP does the filtering**, behind a device worker that checks the limits again. A boost is refused, whoever asks.

The on-platform agent is source only so far, tested with scripted models, and does not have the planners. For planning, connect an external
client: [the playbook shows how](ADOPTION_PLAYBOOK.md#step-4-connect-your-ai-agent).

## 1. Weekend Mechanic 2-Car Garage

**Persona:** `weekend-mechanic-2car` · **Tier:** Starter (~$150, with speakers and sub you already have)

**The problem.** A concrete slab, bare walls, and a square bay of 6.1 x 6.1 x 2.6 m. Length and width are equal, so their axial modes land on
the same frequencies: twice at 28.1 Hz and twice at 56.2 Hz. One bass note booms at the bench and vanishes a step away.

**How Garage Audio handles it.**

- **Find the cause.** The [room mode advisor](room-acoustics.md) predicts the stacked modes from three dimensions. In an MCP client, that
  is the tool `room_modes_analyze`.
- **Move first, cut second.** Placement costs nothing. What is left gets one narrow cut in CamillaDSP: **-6 dB at 56.2 Hz**, on the sub only.
- **Never boost a null.** A boost there costs amplifier power and cone travel, and the null stays.
- **Limit every output.** The mains stop at -8.5 dBFS and the sub at -4.5 dBFS, both below what the
  [limiter advisor](limiter-advisor.md) allows for these drivers and amplifiers.

The cut comes from the room size. Confirm the peak with a [measurement](guides/measurement-walkthrough.md) before you apply it.

```sh
python3 examples/quickstart-audit/run_quickstart_audit.py --preset weekend-mechanic-2car
```

```text
====================================================================================================
GARAGE AUDIO — 60-SECOND ZERO-HARDWARE QUICKSTART AUDIT
====================================================================================================
PERSONA  weekend-mechanic-2car: Weekend mechanic, 2-car garage
  Room      6.1 x 6.1 x 2.6 m, hard floor and bare walls
  Rig       Two sealed bookshelf speakers and a sealed 12 inch subwoofer
  BOM tier  Starter: 2-channel plus sub amplifier, USB DAC and a small Linux computer
  Problem   Length and width are equal, so two axial modes pile up at 56 Hz and the bass booms

MODULES
----------------------------------------------------------------------------------------------------
  [WARN] Room Modes                  Axial modes below 80 Hz: 28.1 (x2), 56.2 (x2), 66.0 Hz. A cut
                                     of -6 dB at 56.2 Hz targets mode (0,2,0).
  [PASS] Crossover                   2.1 with LR4: main/sub at 80 Hz, trims only cut.
  [PASS] Limiter & Subsonic HPF      main -8.5 dBFS (at most -8.22); sub -4.5 dBFS (at most -4.24).
  [N/A]  Thermal Compression         No voice-coil data for this persona.
  [N/A]  Loudness Contour            Played near its reference level: nothing to compensate.
  [PASS] Hearing & 240-min Play Cap  NIOSH dose 7 %, at most 78 dBA at the ear, 180 of 240 min of
                                     playback.
  [PASS] CamillaDSP Safety Linter    5 of 5 checks passed on 3 outputs. Highest gain of a chain 0
                                     dB.

SAFETY SCORECARD: 5 HARD GUARDRAILS
----------------------------------------------------------------------------------------------------
  [PASS] Cut-only EQ                 <= 0 dB              highest gain 0 dB
  [PASS] Limiter on every output     -12.0..-0.1 dBFS     main -8.5, sub -4.5 dBFS
  [N/A]  Tweeter HPF                 >= 800 Hz            no output drives a tweeter directly
  [N/A]  Ported subsonic HPF         >= 0.75 x tuning     no ported box in this system
  [PASS] 4-hour play cap             <= 240 min           180 min of playback

FINDINGS AND GUIDANCE
----------------------------------------------------------------------------------------------------
  Room Modes
    - WARN: The length is the same as width: their axial modes pile up at the same frequencies.
    - WARN: Axial modes (0,1,0) and (1,0,0) coincide at 28.11 Hz.
    - WARN: Axial modes (0,2,0) and (2,0,0) coincide at 56.23 Hz.
    - and 5 more, see --json
    > Move the subwoofer or the seat first, then lower what is left with a narrow cut.
    > Never boost a null: modal nulls and SBIR dips are fixed by moving the speaker, sub or
      listener. Correct peaks with cuts only.

====================================================================================================
OVERALL VERDICT  WARN: no hard limit is broken, but read the guidance first.
====================================================================================================
The persona values are ILLUSTRATIVE and not measurements. Replace them with your own.
Read-only: no sound was played, no file was written and no setting was applied.
```

**Build it:** [stereo with a subwoofer (2.1)](recipes/sub-2.1.md) and the
[room modes guide](guides/room-modes-and-standing-waves-guide.md).

## 2. Woodshop Active Bi-Amp Horns

**Persona:** `woodshop-biamp-horns` · **Tier:** Pro Bi-Amp (~$1,500)

**The problem.** A dust collector and a table saw invite you to turn up. The speakers are active 2-way, with 1 inch compression drivers on
horns and **no passive crossover**. Whatever leaves the amplifier reaches the tweeter, so one low-frequency transient can end it.

**How Garage Audio handles it.**

- **Tweeter high-pass, never below 800 Hz.** This build crosses at 1600 Hz with a 4th-order Linkwitz-Riley filter (LR4). On the Docker
  stack, bi-amp does not play at all without a tweeter high-pass.
- **Subsonic high-pass at 45 Hz** for the ported woofers, whose ports are tuned to 55 Hz. Below the tuning, nothing holds the cone.
- **A limiter per output:** -3.5 dBFS for the woofers, -10.5 dBFS for the tweeters.
- **A noise dose for your ears.** The [hearing safety advisor](hearing-safety-advisor.md) adds saw and music into one day after NIOSH and
  OSHA. Here it warns that 88 dBA still reach the ear at the saw, through the earmuffs.

> **DSP is not enough for a bare tweeter.** Add a series film capacitor too: it still protects when the software does not run
> ([two protections](guides/active-biamp-crossover-guide.md#two-protections)). And do not turn music up to drown out a saw.

```sh
python3 examples/quickstart-audit/run_quickstart_audit.py --preset woodshop-biamp-horns
```

```text
====================================================================================================
GARAGE AUDIO — 60-SECOND ZERO-HARDWARE QUICKSTART AUDIT
====================================================================================================
PERSONA  woodshop-biamp-horns: Woodshop with active horns
  Room      8.5 x 5.2 x 3.0 m, open shop with machines
  Rig       Active 2-way: ported 10 inch PA woofers and 1 inch compression drivers on horns
  BOM tier  Advanced: 4-channel DAC and one amplifier channel for each driver
  Problem   Shop noise invites more volume, and no passive crossover protects the tweeters

MODULES
----------------------------------------------------------------------------------------------------
  [WARN] Room Modes                  Axial modes below 80 Hz: 20.2, 33.0, 40.4, 57.2, 60.5, 66.0 Hz.
                                     A cut of -4 dB at 66 Hz targets mode (0,2,0).
  [PASS] Crossover                   biamp-2way with LR4: tweeter at 1600 Hz, trims only cut.
  [PASS] Limiter & Subsonic HPF      main -3.5 dBFS (at most -2.99), subsonic HPF 45 Hz; tweeter
                                     -10.5 dBFS (at most -9.98).
  [N/A]  Thermal Compression         No voice-coil data for this persona.
  [N/A]  Loudness Contour            Played near its reference level: nothing to compensate.
  [WARN] Hearing & 240-min Play Cap  NIOSH dose 24 %, at most 88 dBA at the ear, 180 of 240 min of
                                     playback.
  [PASS] CamillaDSP Safety Linter    7 of 7 checks passed on 4 outputs. Highest gain of a chain 0
                                     dB.

SAFETY SCORECARD: 5 HARD GUARDRAILS
----------------------------------------------------------------------------------------------------
  [PASS] Cut-only EQ                 <= 0 dB              highest gain 0 dB
  [PASS] Limiter on every output     -12.0..-0.1 dBFS     main -3.5, tweeter -10.5 dBFS
  [PASS] Tweeter HPF                 >= 800 Hz            high-pass at 1600 Hz
  [PASS] Ported subsonic HPF         >= 0.75 x tuning     main: 45 Hz, port at 55 Hz
  [PASS] 4-hour play cap             <= 240 min           180 min of playback

FINDINGS AND GUIDANCE
----------------------------------------------------------------------------------------------------
  Room Modes
    - WARN: Axial modes (0,3,0) and (5,0,0) are close at 98.94 Hz and 100.88 Hz.
    - WARN: The mode count falls from one 1/3-octave band to the next at 24.8 Hz, 49.6 Hz, 78.7 Hz
      (Bonello check).
    - WARN: The room proportions are outside the approximate Bolt area.
    > Move the subwoofer or the seat first, then lower what is left with a narrow cut.
    > Never boost a null: modal nulls and SBIR dips are fixed by moving the speaker, sub or
      listener. Correct peaks with cuts only.
  Hearing & 240-min Play Cap
    - WARN: The loudest segment has 88.0 dBA at the ear.
    > The protection still leaves more than 85 dBA during: table saw. Check the fit, wear earplugs
      under earmuffs, or keep further away.

====================================================================================================
OVERALL VERDICT  WARN: no hard limit is broken, but read the guidance first.
====================================================================================================
The persona values are ILLUSTRATIVE and not measurements. Replace them with your own.
Read-only: no sound was played, no file was written and no setting was applied.
```

**Build it:** [bi-amp recipe](recipes/bi-amp.md) and [crossover commissioning](guides/active-biamp-crossover-guide.md). The live tuning
policy has one limiter ceiling for all outputs, so take [the lowest](guides/first-time-setup-checklist.md#before-any-sound).

## 3. Suburban Driveway Quiet Hours

**Persona:** `suburban-driveway-quiet-hours` · **Tier:** Enthusiast (~$500)

**The problem.** It is 9:30 PM, the door is open, and the music plays at 62 dB. It sounds thin, because the ear loses bass first when the
level drops. The usual fix, a bass boost, wakes the neighbors or clips the amplifier.

**How Garage Audio handles it.**

- **Cut the midrange, not boost the bass.** The [loudness contour advisor](loudness-contour-advisor.md) follows ISO 226:2003. Between 78 dB
  and 62 dB it lowers the midrange by 6.4 dB, and the balance comes back.
- **A conservative limiter** at -9 dBFS, below the -8.22 dBFS that these speakers allow.
- **A short session:** 90 of at most 240 minutes.

The contour is worked out for one listening level. Turning the volume back up brings the bass up with it. No filter knows your local noise
rules either: see [neighbor noise and the open door](guides/neighbor-noise-and-open-door.md).

**About the tier:** the audit calls the parts of this rig Starter, because two channels are enough to play it. The Enthusiast budget adds the
calibrated microphone that shows how loud 62 dB really is, and room for a sub.

```sh
python3 examples/quickstart-audit/run_quickstart_audit.py --preset suburban-driveway-quiet-hours
```

```text
====================================================================================================
GARAGE AUDIO — 60-SECOND ZERO-HARDWARE QUICKSTART AUDIT
====================================================================================================
PERSONA  suburban-driveway-quiet-hours: Suburban driveway, quiet hours
  Room      Open garage door and driveway, 9:30 PM to 11:00 PM
  Rig       Two sealed bookshelf speakers down to 55 Hz
  BOM tier  Starter: 2-channel amplifier, USB DAC and a small Linux computer
  Problem   At 62 dB the bass seems to vanish, and the neighbors are asleep

MODULES
----------------------------------------------------------------------------------------------------
  [N/A]  Room Modes                  Open air: there is no closed room to model.
  [N/A]  Crossover                   No active crossover: the passive speaker does the splitting.
  [PASS] Limiter & Subsonic HPF      main -9 dBFS (at most -8.22).
  [N/A]  Thermal Compression         No voice-coil data for this persona.
  [PASS] Loudness Contour            62 dB against 78 dB, ISO 226:2003: the midrange is cut by 6.4
                                     dB, the bass is never boosted.
  [PASS] Hearing & 240-min Play Cap  NIOSH dose 0 %, at most 62 dBA at the ear, 90 of 240 min of
                                     playback.
  [PASS] CamillaDSP Safety Linter    5 of 5 checks passed on 2 outputs. Highest gain of a chain -0.6
                                     dB.

SAFETY SCORECARD: 5 HARD GUARDRAILS
----------------------------------------------------------------------------------------------------
  [PASS] Cut-only EQ                 <= 0 dB              highest gain 0 dB
  [PASS] Limiter on every output     -12.0..-0.1 dBFS     main -9 dBFS
  [N/A]  Tweeter HPF                 >= 800 Hz            no output drives a tweeter directly
  [N/A]  Ported subsonic HPF         >= 0.75 x tuning     no ported box in this system
  [PASS] 4-hour play cap             <= 240 min           90 min of playback

====================================================================================================
OVERALL VERDICT  PASS: every check that applies has passed.
====================================================================================================
The persona values are ILLUSTRATIVE and not measurements. Replace them with your own.
Read-only: no sound was played, no file was written and no setting was applied.
```

**Get the filters.** `--emit-yaml` prints this build as a CamillaDSP snippet. It is a preview: nothing is applied. The playbook shows
[the whole snippet](ADOPTION_PLAYBOOK.md#preview-the-camilladsp-filters).

```sh
python3 examples/quickstart-audit/run_quickstart_audit.py --preset suburban-driveway-quiet-hours --emit-yaml
```

**Build it:** [stereo recipe](recipes/stereo-2.0.md) and the
[low-volume guide](guides/low-volume-loudness-compensation-guide.md).

## 4. Summer Detailing Bay Ported Sub

**Persona:** `summer-detailing-bay-sub` · **Tier:** Enthusiast / Pro (~$500 to $1,000)

**The problem.** It is +40 °C in the bay, and a ported 15 inch subwoofer works for three and a half hours. The voice coil heats up, its
resistance rises, and the bass gets quieter. That is thermal power compression. Whoever turns up to get the level back heats the coil
further, until the glue or the former gives in.

**How Garage Audio handles it.**

- **Calculate the coil temperature first.** The [thermal compression advisor](thermal-compression-advisor.md) expects 99 °C, of the 200 °C
  that the former takes, and a loss of 1.2 dB.
- **Subsonic high-pass at 28 Hz.** The box is tuned to 35 Hz, so the floor is 26.25 Hz (0.75 x 35).
- **Limiter at -5.5 dBFS** on the sub. It caps the peaks. Heat follows the average level, so if the advisor asks for a trim,
  [the trim does the cooling](thermal-compression-advisor.md#the-limiter-does-not-cool-the-trim-does).
- **An end in sight:** 210 of at most 240 minutes.

This is a calculation from data-sheet values. Nothing measures the coil while you play.

```sh
python3 examples/quickstart-audit/run_quickstart_audit.py --preset summer-detailing-bay-sub
```

```text
====================================================================================================
GARAGE AUDIO — 60-SECOND ZERO-HARDWARE QUICKSTART AUDIT
====================================================================================================
PERSONA  summer-detailing-bay-sub: Summer detailing bay
  Room      7.3 x 4.3 x 2.9 m, +40 C in the afternoon
  Rig       Two sealed 10 inch PA speakers and a ported 15 inch subwoofer tuned to 35 Hz
  BOM tier  Mid: 2-channel amplifier, separate 500 W subwoofer amplifier and a USB DAC
  Problem   A hot voice coil loses level, and below its tuning a ported cone is not held back

MODULES
----------------------------------------------------------------------------------------------------
  [WARN] Room Modes                  Axial modes below 80 Hz: 23.5, 39.9, 47.0, 59.1, 70.5, 79.8 Hz.
                                     A cut of -5 dB at 47 Hz targets mode (2,0,0).
  [PASS] Crossover                   2.1 with LR4: main/sub at 90 Hz, trims only cut.
  [PASS] Limiter & Subsonic HPF      main -3.5 dBFS (at most -2.99); sub -5.5 dBFS (at most -5.02),
                                     subsonic HPF 28 Hz.
  [PASS] Thermal Compression         At +40 C the coil reaches 99 C of 200 C and costs 1.2 dB.
  [N/A]  Loudness Contour            Played near its reference level: nothing to compensate.
  [PASS] Hearing & 240-min Play Cap  NIOSH dose 22 %, at most 82 dBA at the ear, 210 of 240 min of
                                     playback.
  [PASS] CamillaDSP Safety Linter    6 of 6 checks passed on 3 outputs. Highest gain of a chain 0
                                     dB.

SAFETY SCORECARD: 5 HARD GUARDRAILS
----------------------------------------------------------------------------------------------------
  [PASS] Cut-only EQ                 <= 0 dB              highest gain 0 dB
  [PASS] Limiter on every output     -12.0..-0.1 dBFS     main -3.5, sub -5.5 dBFS
  [N/A]  Tweeter HPF                 >= 800 Hz            no output drives a tweeter directly
  [PASS] Ported subsonic HPF         >= 0.75 x tuning     sub: 28 Hz, port at 35 Hz
  [PASS] 4-hour play cap             <= 240 min           210 min of playback

FINDINGS AND GUIDANCE
----------------------------------------------------------------------------------------------------
  Room Modes
    - WARN: Axial modes (5,0,0) and (0,0,2) are close at 117.47 Hz and 118.28 Hz.
    - WARN: Axial modes (5,0,0) and (0,3,0) are close at 117.47 Hz and 119.65 Hz.
    - WARN: Axial modes (0,0,2) and (0,3,0) are close at 118.28 Hz and 119.65 Hz.
    - and 1 more, see --json
    > Move the subwoofer or the seat first, then lower what is left with a narrow cut.
    > Never boost a null: modal nulls and SBIR dips are fixed by moving the speaker, sub or
      listener. Correct peaks with cuts only.

====================================================================================================
OVERALL VERDICT  WARN: no hard limit is broken, but read the guidance first.
====================================================================================================
The persona values are ILLUSTRATIVE and not measurements. Replace them with your own.
Read-only: no sound was played, no file was written and no setting was applied.
```

**Build it:** [subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md) and the
[2.1 recipe](recipes/sub-2.1.md). For the amplifier in the same heat, see the
[environment advisor](environment-advisor.md).

## 5. Unsafe DIY Rig Caught Before Power-On

**Persona:** `unsafe-diy-rig-caught` · **Safety case study**

**The problem.** Parts without data sheets, settings from a forum, and a party tonight. Every one of these mistakes is common, and each can
destroy a driver or harm your hearing:

| Mistake | In this rig | Limit | Fix |
|---|---|---|---|
| Bass boost | +6 dB on the sub | 0 dB at most | Remove it, and cut what is too loud |
| Tweeter crossed too low | 500 Hz | 800 Hz at least | This driver needs 1000 Hz, twice its resonance |
| No limiter | Missing on all three ways | -12.0 to -0.1 dBFS | End every output with one |
| No subsonic filter | Ported box at 35 Hz | 0.75 x tuning at least | High-pass at 26.25 Hz or higher |
| Endless session | 360 min | 240 min at most | Stop after 4 hours |

**How Garage Audio handles it.** The audit finds all five offline and ends with **exit code 1, before an amplifier is ever switched on**. A
script or an agent can stop right there.

```sh
python3 examples/quickstart-audit/run_quickstart_audit.py --preset unsafe-diy-rig-caught
```

```text
====================================================================================================
GARAGE AUDIO — 60-SECOND ZERO-HARDWARE QUICKSTART AUDIT
====================================================================================================
PERSONA  unsafe-diy-rig-caught: Unsafe DIY rig, caught in time
  Room      6.0 x 4.0 x 2.5 m, concrete box
  Rig       Active 2-way horns and a ported 15 inch subwoofer on an oversized amplifier
  BOM tier  Second-hand: parts without data sheets and settings copied from a forum
  Problem   Bass boost, horns crossed too low, no limiter, no subsonic filter and a 6-hour party

MODULES
----------------------------------------------------------------------------------------------------
  [WARN] Room Modes                  Axial modes below 80 Hz: 28.6, 42.9, 57.2, 68.6 Hz.
  [FAIL] Crossover                   biamp-2way-sub with LR4: main/sub at 90 Hz, tweeter at 500 Hz,
                                     trims only cut. 5 violations.
  [FAIL] Limiter & Subsonic HPF      main without limiter (at most -2.99); tweeter without limiter
                                     (at most -9.98); sub without limiter (at most -9.02), no
                                     subsonic HPF.
  [FAIL] Thermal Compression         At +35 C the coil reaches 252 C of 200 C and costs 2.8 dB. Only
                                     the first 240 min are judged.
  [N/A]  Loudness Contour            Played near its reference level: nothing to compensate.
  [FAIL] Hearing & 240-min Play Cap  NIOSH dose 1512 %, at most 98 dBA at the ear, 360 of 240 min of
                                     playback.
  [FAIL] CamillaDSP Safety Linter    3 of 7 checks passed on 5 outputs. Highest gain of a chain +5.7
                                     dB.

SAFETY SCORECARD: 5 HARD GUARDRAILS
----------------------------------------------------------------------------------------------------
  [FAIL] Cut-only EQ                 <= 0 dB              +6 dB in sub_eq_1
                                     Fix: Remove the boost and cut what is too loud instead.
  [FAIL] Limiter on every output     -12.0..-0.1 dBFS     main: no limiter; tweeter: no limiter;
                                     sub: no limiter
                                     Fix: End every output with a limiter from -12.0 to -0.1 dBFS.
  [FAIL] Tweeter HPF                 >= 800 Hz            high-pass at 500 Hz
                                     Fix: Move the tweeter high-pass to at least 800 Hz and twice
                                          its resonance.
  [FAIL] Ported subsonic HPF         >= 0.75 x tuning     sub: no high-pass, port at 35 Hz
                                     Fix: Add a subsonic high-pass: sub at least 26.25 Hz.
  [FAIL] 4-hour play cap             <= 240 min           360 min of playback
                                     Fix: Stop playback after 240 min.

FINDINGS AND GUIDANCE
----------------------------------------------------------------------------------------------------
  Room Modes
    - WARN: Axial modes (0,2,0) and (3,0,0) coincide at 85.75 Hz.
    - WARN: Axial modes (0,0,2) and (5,0,0) are close at 137.2 Hz and 142.92 Hz.
    - WARN: Axial modes (0,4,0) and (6,0,0) coincide at 171.5 Hz.
    - and 1 more, see --json
    > Move the subwoofer or the seat first, then lower what is left with a narrow cut.
    > Never boost a null: modal nulls and SBIR dips are fixed by moving the speaker, sub or
      listener. Correct peaks with cuts only.
  Crossover
    - FAIL: crossovers.tweeter_hz of 500 Hz is below the tweeter protection floor of 1000 Hz
    - FAIL: safety_checks.tweeter_hpf_hz of 500 Hz is below the tweeter protection floor of 1000 Hz
    - FAIL: filter tweeter_highpass: the tweeter high-pass is not at or above 1000 Hz
    - and 3 more, see --json
    > Raise the tweeter high-pass to at least 1000 Hz.
  Limiter & Subsonic HPF
    - FAIL: main: limiter.clip_limit: must be a finite number of at most 0 dBFS
    - FAIL: main: limiter.enabled: must be true; the limiter cannot be switched off
    - FAIL: main: camilladsp_preview.pipeline: channel 0 must end with the limiter
    - and 14 more, see --json
    > main: set the limiter to -2.99 dBFS or lower.
    > tweeter: set the limiter to -9.98 dBFS or lower.
    > sub: set the limiter to -9.02 dBFS or lower and a subsonic high-pass to 26.3 Hz.
  Thermal Compression
    - FAIL: After 240 min the coil is at 252.3 C, 52.3 C above the 200 C of the kapton_polyimide
      former; it ends at 252.3 C.
    - WARN: The hot coil costs 2.82 dB of power and up to 5.63 dB of SPL.
    - WARN: The coil takes 831.5 W at 20 C and 434.7 W hot, of 500 W rated.
    > Set the limiter first, as the limiter module says, and audit again.
  Hearing & 240-min Play Cap
    - FAIL: The NIOSH dose of the day is 1511.9 %, or 96.8 dBA over 8 hours.
    - FAIL: The OSHA permissible exposure is used to 227.4 %.
    - WARN: The OSHA action level is used to 454.7 %.
    - and 2 more, see --json
    > Stop playback after 240 min; that is the 4-hour play cap of Garage Audio.
    > Turn the volume or a DSP gain down by at least 10.1 dB, to 87.9 dBA of music at the loudest
      and stop after 240 min. Then the dose of the day is below 100 % and the music is not above 100
      dBA at the ear. For the careful target of 50 % it takes 13.1 dB.
    > Without a cut, stop the music after 23 min instead.
    > and 2 more, see --json
  CamillaDSP Safety Linter
    - FAIL: Output 4: the chain reaches +5.67 dB at 39.09 Hz; the limit is 0 dB.
    - FAIL: Output 0 has no limiter.
    - FAIL: Output 1 has no limiter.
    - and 7 more, see --json
    > Remove the boost, lower the Q of a resonant high-pass or low-pass to 0.7071, or lower the gain
      before it.
    > Prefer cuts: headroom that covers a boost can be changed later.
    > End the pipeline with a Limiter on every routed output.
    > and 2 more, see --json

====================================================================================================
OVERALL VERDICT  FAIL: do NOT power on the amplifier before this is fixed.
====================================================================================================
The persona values are ILLUSTRATIVE and not measurements. Replace them with your own.
Read-only: no sound was played, no file was written and no setting was applied.
```

**Check your own configuration** with the [DSP linter example](../examples/dsp-linter/lint_dsp_config.py), which reads CamillaDSP YAML. The
playbook has [the commands](ADOPTION_PLAYBOOK.md#lint-your-configuration). A pass is not a permission to play loud.

## Build yours and share it

Your garage is not one of these five. That is why your numbers matter.

1. **[Star and fork the repository](https://github.com/blankenshipz/garage-audio)**, so that other builders find it and you have a place for
   your changes.
2. **Run the 60-second offline audit:**

   ```sh
   python3 examples/quickstart-audit/run_quickstart_audit.py --all
   ```

3. **Go from zero to your first calibrated song** with the [adoption playbook](ADOPTION_PLAYBOOK.md).
4. **Share your rig.** [Open an issue](https://github.com/blankenshipz/garage-audio/issues/new/choose) or a pull request with your rig
   profile, room dimensions and hardware notes. What failed helps as much as what worked. Leave out serial numbers, addresses and host names.

A blueprint takes one JSON file and a few lines:
[contribute your own garage build](guides/garage-build-blueprints.md#contribute-your-own-garage-build-blueprint).
Looking for recipes by task instead? See the [use-case cookbook](guides/use-cases.md).
