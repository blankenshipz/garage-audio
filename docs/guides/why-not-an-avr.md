# Why this project exists, and why you might not just buy an AVR

This page was moved out of the top-level README. It explains the motivation. It makes no
performance claims: see the [status section of the README](../../README.md#status) for what
is and is not verified.

## Why it exists

A DIY networked stereo can quickly become several unrelated systems: a music
receiver, a DSP configuration, a room-measurement tool and a collection of scripts.
Changing one leaves questions elsewhere: Which output is active? Which filters
will load next time? Does this curve describe a real measurement or just a prediction?

The useful part is the connection between those tasks. Ask an agent why a player
is silent, have it read the actual readiness state, then inspect the same result in
the dashboard. Import a room measurement, discuss the peaks and prepare a bounded
EQ proposal while keeping the original data and a rollback path. Configuration
becomes an inspectable workflow rather than a pile of disconnected settings.

This is for self-hosters building a garage stereo, workshop system or listening-room
experiment who are comfortable with Linux, Docker and physical audio hardware.
It is an early-stage integration project, **not a plug-and-play receiver or a fully
autonomous calibration appliance**. Spotify stereo is the demonstrated playback
path; broader provider integration and physical room correction need further work.

## Why build this instead of using an AVR?

The advantage is **programmability and control, not more amplifier watts or a
promise of better sound**. A traditional audio/video receiver packages a great deal
into one appliance. Garage Audio instead exposes the pieces so you can inspect,
adapt and automate the supported workflow rather than stay inside one receiver's
menus and integration choices.

| What you want to control | What the open stack gives you |
|---|---|
| Signal routing and DSP | Inspectable channel maps, headroom, crossovers and cut-only EQ proposals; source code and configuration you can extend rather than a fixed set of presets. Hardware changes still need validation and commissioning. |
| Music sources | A Music Assistant backend separate from the DSP chain, so provider integration does not require replacing your amplifier or EQ engine. Individual source paths still need qualification. |
| Experiments and profiles | Retained measurements, explicit configuration revisions, proposal diffs and rollback workflows: a record of what changed and why, not just a remembered knob position. |
| Automation and assistance | A shared API/MCP workspace where an agent can diagnose prerequisites, organize measurements and prepare changes you can review in the browser. Sound authority remains separate. |

The tradeoff is that **you own the integration**: Linux maintenance, device policy,
cabling, amplification and verification. Many AVRs already offer sophisticated
room correction, network control and convenient calibration; this project does not
claim to outperform them acoustically. An AVR may be the better choice for integrated
amplification, HDMI switching/eARC, surround decoding and appliance-like operation.
Garage Audio is **not a full home-theater AVR replacement**. Choose it when the
ability to understand and extend your music/DSP system is itself part of the goal.

## Related

* [Planning your own system](building-your-own-system.md)
* [What an agent can help you do](agent-workflows.md)
* [Quickstart](quickstart.md)
