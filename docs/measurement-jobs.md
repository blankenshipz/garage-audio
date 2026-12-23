# Executable measurement jobs: file/null and attended hardware

> **Status**
>
> * This page describes the **attended job path**: a person approves the exact manifest of
>   every job before it runs.
> * It is not the path for agents. The supported agent path is the direct tools:
>   `measurement_start` plays a sweep or tone at no more than -12 dBFS, with no approval step
>   by default. See [Measure, improve, verify](guides/measure-improve-verify.md).
> * Neither path has been verified acoustically. The `hardware` adapter is tested only with
>   synthetic fixtures: no real microphone, interface or speaker.

An external agent can use the legacy MCP tools to request one position/channel job,
read the exact server-generated manifest, ask the separately authenticated human
to review it, start the approved job, cancel it, and read durable evidence/history.
The job path calls no language model, and an agent cannot approve a job. The dashboard's
optional [on-platform agent](agent-sdk.md) is separate and has no job tools.
The dashboard uses the same HTTP state. See [API contract](../API_CONTRACT.md); where it
says that `hardware` is always denied, this page is the current one.

`jobs.request` takes an `adapter`:

| Adapter | What it does | Opens audio devices |
|---|---|---|
| `file-null` (default) | Renders generated files through a disposable CamillaDSP process | Never |
| `hardware` | Plays one quiet sweep on one commissioned output and records the calibrated microphone | Only after admission, human approval and execute |

Any other value is refused with `adapter_invalid`.

## What the file/null adapter executes

The server generates bounded mono PCM16 excitation into a generated-ID private
job directory: one-second log sweep, peak at most -40 dBFS, .05-second fades,
.25-second pre-silence and .5-second tail. Sub uses 20–200 Hz; mains 20–1000 Hz.
The exact rate, frames, quantized peak and file hash are approved. A file/null job has a hard
20-second inclusive setup/analysis/shutdown budget. The file/null child reads
this WAV, executes the pinned disposable CamillaDSP FILE route, then applies an
explicitly synthetic LTI fixture (0.8 direct plus 0.1
echo delayed by 24 samples), writes a capture WAV, checks it and estimates a
supported band-limited transfer/IR. This is actual file and child-process work,
**not playback, UMIK capture, calibrated SPL or garage acoustic evidence**.

Format/length/reference hash must match. Capture clipping (<.98 full scale) and
pre-noise (≤-50 dBFS) are checked. Supported estimation is zero-padded FFT
only after usable excitation RMS (1e-6..0.02), response RMS (≥1e-5), bounded RMS
gain ratio (0.02..4), ≥20 dB response/pre-noise SNR and ≥0.5 absolute normalized
shared-reference correlation. Zero, near-zero and uncorrelated noise-only
captures are rejected. These are conservative **shared-reference file/null**
eligibility checks, not a claim of supporting arbitrary delayed acoustic IRs.
The supported transform is
regularized deconvolution, `Y*conj(X)/(abs(X)^2 + 1e-6*max(abs(X)^2))`, restricted
to the approved excitation band, with an inverse FFT. Returned IR samples and
discrete-bin transfer magnitudes are explicitly synthetic band-limited estimates,
not full-band absolute impulse responses. Calibration correction, timing/drift
verification and absolute latency claims are unsupported and remain false.
Failed quality checks do not generate a supported IR; evidence/history retain
the observed failure instead of claiming success.

The dedicated compiler uses mono capture, -6 dB headroom and exactly one isolated
software branch, followed by physical-test mapping to channel index 2/3/4
(counted from 0). Twenty physical FILE channels plus three software probes expose unrequested branches: every other
branch must be exactly zero. Master -60 dB and ceiling -20 dB are fixed. No LR4 stereo/
sub summing, production profile or network control is used. The approved manifest
binds exact config/route/binary/library/version/output bounds. Actual counts,
finite values, silent padding, peaks/RMS/isolation and hashes are verified before
capture analysis. Only the known disposable -66 dB gain is normalized for the
explicit synthetic virtual microphone; raw native electrical levels remain
independently observed. This is not microphone calibration correction.

The fixed root-owned executable is `/opt/garage-audio/dsp/camilladsp`, version
`CamillaDSP 4.1.3 (05e9cfc)`, SHA256
`e69090287d9af87eeb5720d59cf8ebf8cab1ed3adbe24de1dd60b66a47f5385b`.
Fixed root-owned Bookworm library `/opt/garage-audio/dsp/lib/libasound.so.2` has
SHA256 `9dabddc79cc29b4f69058ac7d94ac11e82a4d6d8cc8c9148cb8377705790c7ea`.
Only Camilla/version children receive fixed LD_LIBRARY_PATH, never globally.
A missing or mismatched pin, or a plan rate other than 48000 Hz, is refused with
`camilla_file_unavailable`; there is no fallback renderer. Readiness
fields `camilla_file_available`/unavailable reason are additive on capabilities/status/jobs. Native render evidence binds config/input/output
hashes and approved manifest; the API contract lists exact public fields.

Private generated job paths are opened through anchored non-symlink parent
directories. Config/input/log/output/receipts use exclusive no-follow creation;
existing links, FIFOs, special files, nonprivate parents or any execution artifacts
deny admission before writes or spawning. Config/excitation/version originals are
regular single-link private hash-bound files. Camilla output is an exclusively
reserved inherited FD64; config is a sealed memfd. Neither is reopened from a
caller-selected path. Artifact preservation is terminal: request a new job, never
resume or overwrite one. Parent rescue subreaper remains outside the owned PGID;
emergency guardian death/group kill/journal failure cannot release the execution
lease before owned-group descendants are reaped. It never waits for unrelated
children. `parent-reap.json` retains independent proof even if journal writes fail;
normal public jobs include additive `descendant_reaping`.

The file/null adapter **does not exercise the production native DSP/FIFO graph**. It opens
only generated file artifacts, never ALSA, a default output, PipeWire transport, a
speaker or microphone. The production DSP's mute, volume and ceiling are untouched.

## The hardware adapter

Code: `garage_audio/measurement_hardware.py` and `garage_audio/measurement_correction.py`.
Everything in this section is **untested on real hardware**.

### What it requires

Requesting a job reads files and device metadata; it opens no audio device. All of these
must hold:

* An active plan with target `server-umik-umc` that contains the position and channel.
  Otherwise the code is `plan_required`.
* The server process runs as the device-owner account, UID 1002. The dashboard container in
  `compose.dashboard.yaml` runs as UID 1000, so that deployment refuses hardware jobs.
* `/etc/garage-audio/measurement.json`, root-owned and not writable by others. It names the
  microphone (USB vendor, product, serial, ALSA card, channel, orientation), the SHA256 of its
  calibration, the commissioned outputs and a digital peak from -90 to -60 dBFS.
* `/etc/garage-audio/microphone-calibration.txt`, root-owned, matching that hash and covering
  20-1000 Hz.
* Exactly one connected microphone with that identity. It offers S32_LE capture at 48000 Hz,
  and its capture node belongs to the server's account with mode 0600.
* The root-owned device policy, a matching output device at 48000 Hz, and root-owned
  `/usr/bin/arecord` and `/usr/bin/aplay`.
* A plan at 48000 Hz with the microphone's orientation, and a channel that is one of the
  commissioned outputs.
* A device worker in hardware mode whose active configuration sends that channel to the same
  single output. A channel that drives several speakers (bi-amp, two subs) is refused; use
  `measurement_start` for it.
* The pinned CamillaDSP binary and library described above.

### What it refuses

When a requirement after the plan check is not met, `jobs.request` answers
`hardware_prerequisites_required` and keeps no job. The answer lists general requirements (or
none), not the one that failed. One exception: an output device that is not attached gives the
general `service_unavailable`. `measurement.hardware.status` reports `hardware_capture_available`
without creating a job; it does not check a particular plan or channel.

An admitted job waits in `awaiting_human` like any other. It cannot run without the
[human approval](#independent-human-realm) below, and `jobs.execute` answers
`human_approval_required` until then. Admission grants no permission to play.
If the microphone, policy, correction configuration or job files change later, the approval
is no longer valid.

### What an approved job does

1. Checks admission again and renders the sweep through the graph of the active configuration.
   The limiter is the last processing step; a mixer after it only silences the other outputs.
   This render uses the default protection settings, not the ones in the owner's tuning policy.
   The input is set 12 dB below the commissioned peak. A render that exceeds that peak, or any
   signal on another output, fails.
2. Takes the exclusive device lease, so it fails while another process holds the device.
3. Starts recording and waits up to 2 seconds for real microphone data. Without it, nothing
   is played.
4. Plays the rendered sweep and keeps checking the device identity, the lease and the
   approval. Any change, or 4 seconds from the start of playback, stops both processes.
5. Keeps the raw recording and computes a magnitude response with the microphone calibration
   applied. It needs a peak below .98 full scale, a response RMS of at least 1e-7, at least
   20 dB SNR, a reference correlation of at least 0.1, and a latency below the 0.5-second
   search limit.

The whole job has a hard 30-second budget. The result is a relative magnitude only: not
absolute SPL, and no phase, delay, crossover or improvement claim. The two USB clocks are not
compared (`clock_drift_ppm` is null, `timing_verified` is false). A completed job with passing
checks can be imported into its session with `calibration.capture.import`; file/null jobs are
refused there.

## Independent human realm

Existing bootstrap authentication is explicitly **automation**, including UI
logins with the token; it cannot enroll, approve or elevate. Human endpoints are absent from
MCP and generic operations. Human identity is passed internally from the trusted
HTTP session, never operation arguments or imported text. Registered identity
contexts must match a current verifier, realm, credential version and server epoch.

An operator must separately, manually provision `GARAGE_HUMAN_AUTH_FILE`; no
deployment auto-provisions it and no enrollment/password-writing endpoint exists.
Its regular file and containing directory must be private and operator-owned,
outside application state and the automation-token directory. The JSON verifier
has exactly `user`, `realm`, `version` (positive integer), `salt` (32–64 lowercase
hex characters), `password_hash` (64 lowercase hex), `iterations` (200000–1000000).
Hash algorithm: PBKDF2-HMAC-SHA256 over the independent human password and decoded
salt. The password must have 16–1024 characters. Passwords are never stored or
logged by the application; do not reuse the bootstrap credential. The repository ships no human credentials.

Human login issues a separate HttpOnly SameSite cookie/CSRF, 300-second session
and 60-second fresh-auth interval. Reauthentication revokes the previous session's
authority. Both exact loopback Host/Origin and actual loopback TCP peer are required;
the listening socket must be bound exactly 127.0.0.1. Wildcard/shared/container
listeners always deny, even when accessed via localhost or a collapsed loopback
proxy peer. Channel checks precede human body parsing. `human_approval_available`
and its explicit unavailable reason are returned by capabilities/status/jobs;
UI must not transmit credentials on the shared production container.
Forwarded headers are ignored. LAN plaintext and ordinary Docker NAT are not proof
of confidentiality/loopback. For future approvals an operator must arrange a
vetted confidential path terminating at the application's real loopback boundary;
publishing a host loopback port or simply asserting an SSH tunnel is insufficient
if the app sees a non-loopback peer. No SSH/router/firewall changes are made here.

Approve binds the exact canonical SHA256 manifest to user/session/version/realm,
server epoch and expiry. An approval lasts at most 60 seconds, and a job still running
when it expires is stopped. A file/null manifest (version 2) includes original
session revision, synthetic device/calibration/map/timing fields, excitation provenance, all time budgets,
ceiling/startup policy/profile and explicit unverified native-DSP/receipt hashes.
A hardware manifest (version 4) includes the session revision, the full admission record, the
bound correction graph, excitation provenance, time budgets and the commissioned peak.
The internal one-use grant is private, never returned to MCP, and durably consumed
before spawn. No bearer grant or presence string is accepted. Input mutation,
cancel, logout, credential/version changes, policy mutation, revocation or restart
invalidates authority. No restart resumes a job or restores an approval.

## Lifecycle and bounded state

Jobs persist `awaiting_human → approved → running → completed/failed`, or terminal
cancel/revoke/expiry/invalidation. Approval and execution are serialized under a
private file lock; one global execution lease admits only one child pipeline.
The guardian inherits the lease descriptor and retains it through worker reaping,
so supervisor death does not release serialization before owned child shutdown.
The application lock is released while children run, so cancel remains callable.
The guardian binds its expected parent before admission, supervises its own
worker, enforces deadline and stops/reaps it on cancellation or parent loss.
An inherited anonymous control-pipe reader binds the actual owner lifetime and
epoch, not just PID. Only the owner retains its writer; EOF denies admission or
stops the worker, including repeated immediate death before guardian startup.
Cancel poisons authority in memory and closes control/signals the owned child
before journal writes. Persistence failure cannot skip stop or revive a grant;
the read projection marks revoked state with `journal_repair_required`, and
explicit journal retry/startup invalidation preserves fail-close behavior.
The server monitor independently verifies context/hash/credential continuity and
records actual exit status. It signals only its own still-live subprocess/group,
never a persisted PID, process name or unrelated service. Child environment is
allowlisted and excludes authentication/secret references.

At most 24 jobs, 256 KiB per job record, 400000 bytes per WAV read and 32 MiB total job
artifacts. Execute needs 9 MiB of that free. One file/null render at 48000 Hz keeps about
7.8 MB of native output, so the artifact limit is normally reached after about three completed
jobs, well before 24. Nothing is evicted; an operator must archive old jobs.
Existing import/proposal storage limits are unchanged. Original imported responses
and conservative proposals are retained separately; synthetic captures never
silently become measured garage responses. History/progress/next actions come
from actual persisted deterministic state. Errors and failed-run evidence remain
available. A synthetic job is always labelled `source: "synthetic"`.

## Executable proof

`tests/measurement_jobs.py` exercises actual child completion, cancellation,
crash, timeout, hash/context loss, replay, expiry, credential change, restart,
global serialization, concurrent approve/cancel, clipping and forged identity.
`tests/measurement_job_lifecycle.py` kills an actual supervisor and verifies the
guardian reaps its worker and restart cannot resume. `tests/measurement_signal.py`
checks FFT roundtrip, known synthetic transfer, bounds and quality failures.
`tests/measurement_camilla.py` covers unsafe artifacts, the pinned binary and process reaping.
`tests/measurement_human_channel.py` checks that a wildcard listener denies human login.
`tests/measurement_hardware.py` runs the hardware adapter with a synthetic microphone, recorder
and player: approval, completion, cancel and deadline. It opens no device.
`tests/measurement_correction.py` checks the correction render, output isolation and revocation
when the configuration changes.
`tests/measurement_jobs_http_mcp.py` uses the actual official SDK, authenticated HTTP, separate isolated verifier/login/CSRF, exact manifest approval, child
execution, shared evidence, resource/prompt, reauth/logout and denials. Test
credentials are isolated fixtures only. These are local executable checks, not
deployed human authority, hardware capture, native DSP or acoustic acceptance.
Most of them need the pinned CamillaDSP files under `/opt/garage-audio/dsp` and the Python
dependencies, so `scripts/run-synthetic-tests` does not run them. Of the files above, the CI
workflow runs only `tests/measurement_hardware.py`.
Set `GARAGE_TEST_RECEIPT_DIR` to a private external test receipt directory to retain
sanitized public job state, manifests, generated WAVs, evidence, guardian exits
and complete child stdout/stderr before fixture cleanup. Internal grants,
passwords and verifier files are explicitly excluded from this retained bundle.
