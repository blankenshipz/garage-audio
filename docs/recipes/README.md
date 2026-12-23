# Recipes: one page per speaker layout

Pick the page that matches your speakers. Every page has the same sections in the same order, from the
parts to the way back.

| Recipe | Speakers | DAC outputs | Before the first Play |
|---|---|---|---|
| [Stereo (2.0)](stereo-2.0.md) | Two full-range speakers | 2 | Check left and right |
| [Stereo with a subwoofer (2.1)](sub-2.1.md) | Two speakers and one powered sub | 3 | Set the sub's own controls |
| [Stereo with two subwoofers (2.2)](dual-sub-2.2.md) | Two speakers and two powered subs | 4 | Set the controls of both subs |
| [Bi-amp](bi-amp.md) | Two two-way speakers with one amplifier channel per driver | 4 | **Protect the tweeters** |

New to this? Start with stereo. The step from 2.0 to 2.1 is small. Bi-amp is the only layout in which a
wiring mistake can destroy a driver in a moment.

> **Tested so far:** only stereo playback on the reference installation. 2.1, 2.2 and bi-amp have not been
> tested on real hardware by the maintainers. A test compiles the example configuration on each page and
> checks its protection. That says nothing about your amplifiers, cables or room.

## Not supported

* **Two zones**, such as separate music in the garage and on the patio from one DAC. The four outputs of a
  layout always play the same music. Do not use 2.2 or bi-amp as a substitute. An agent can
  [join players in other rooms](../guides/agent-workflows.md#play-in-two-rooms) in Music Assistant, but
  those rooms play the same music on their own hardware.
* Bi-amp together with a subwoofer, three-way active speakers and surround sound. A layout has at most four
  outputs.

## Before you start

These pages assume that the audio stack is installed. If it is not, read
[planning your own system](../guides/building-your-own-system.md) first. To choose a DAC, see
[hardware compatibility](../hardware-compatibility.md).

The examples use outputs 1 to 4. Yours can differ: the UMC1820 profile, for example, uses 3 and 4 for
stereo. The outputs in a configuration must equal those in your
[device policy](../hardware-profiles.md#set-up-your-dac), in the same order. All fields are described in
[audio configuration](../audio-configuration.md#role-based-topologies).
