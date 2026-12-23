# Third-party software

The root MIT license (copyright (c) 2026 Zach Blankenship) covers original Garage Audio code, not third-party software,
upstream-derived patches, recordings, or supplied calibration files.

* **CamillaDSP 4.1.3** declares GPL-3.0-only OR MPL-2.0. Unmodified binary,
  corresponding source, hashes and both license texts are retained in `vendor/dsp`.
  See [provenance](vendor/dsp/PROVENANCE.md) for exact upstream URLs.
* **ALSA lib 1.2.8 / Debian 1.2.8-1+b1**: library, corresponding source and Debian
  build metadata are retained in `vendor/dsp`; LGPL and Debian copyright notices
  are in `vendor/dsp/licenses`. These are not relicensed under MIT.
* **Music Assistant** images and dependencies retain upstream terms.
  `vendor/ma-volume/manifest.json` pins the base and patch hashes; the patch modifies
  upstream files without replacing their notices. Upstream:
  https://github.com/music-assistant/server (Apache-2.0).
* **Squeezelite** retains upstream GPL-3.0 terms. Optional gain-witness patch inputs
  and pinned provenance are under `vendor/squeezelite-gain`; upstream:
  https://github.com/ralph-irving/squeezelite. Any derivative binary release must
  retain corresponding source, build instructions and upstream license.
* **pycamilladsp 4.0.0** (distribution name `camilladsp`) is GPL-3.0 (the GNU General
  Public License version 3 text in the pinned archive's `LICENSE.txt`; the archive does not
  state "only" or "or later"). `requirements.txt` pins the upstream source archive at commit
  `fdc0d163e02dd73206a493402b43c83502ad83d7`.
  It is downloaded at install time and is not bundled in this repository. Several
  `garage_audio` modules import it at runtime (`watchdog`, `audio_container`, `broker`,
  `control`, `audio_zero_check`, `daemon`). It is not relicensed under MIT. Upstream:
  https://github.com/HEnquist/pycamilladsp.
* **Soloist**, the Spotify Connect receiver binary that Music Assistant runs, is third-party,
  closed-source software. It is not part of this repository and is not redistributed by it.
  Its origin, version and license terms are not documented here
  ([known gaps](docs/operations/install.md#known-gaps)); nothing here grants rights to it.
* **Other direct Python dependencies** in `requirements.txt` are installed from PyPI, not
  bundled. Licenses as declared by the pinned releases: PyYAML, mcp, PyJWT and jsonschema
  MIT; Pillow MIT-CMU; cryptography Apache-2.0 OR BSD-3-Clause; websocket-client and
  music-assistant-client Apache-2.0.
* Python, container and OS dependencies retain their own licenses. Requirements
  locks and image pins identify dependencies, not MIT permissions.

Do not remove retained vendor sources/licenses to reduce a release archive. The
Python wheel is not the complete Linux audio deployment and does not bundle DSP
binaries. No independently reproducible upstream binary build or blanket licensing
clearance is claimed.
