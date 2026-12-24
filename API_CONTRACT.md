# Dashboard / MCP application contract

## Room/photo and listening-profile operations

The additive [room contract](API_CONTRACT_ROOM.md) defines strict `rooms.*` and
`listening_profiles.*` schemas. They use the existing authenticated, same-origin,
CSRF-protected POST `/api/operations` and `{ok,result,error}` envelope, under the
same thread/process Application lock. Optimistic `expected_version` conflicts
return `error.code:"version_conflict"`; domain errors never include private paths.
The existing 1MiB request limit remains; photo base64 is capped at700000 characters.
Photo bytes are read using `rooms.photo_get {id,photo_id}`, never a public GET URL.

Named MCP tools/resources and the quiet REW binding journey are documented in
[agent access](docs/agents.md). The additive source inventory is34tools/5resources/
1prompt; original sound/approval operations are unchanged. Listening plans are
distinct from the existing offline DSP `profiles.*`: no automatic acoustic EQ,
hardware capture, filter application, master-volume or mute mutation occurs.
Confirmed maps and measured imports are required for valid source binding; photos
alone cannot supply response measurements, exact geometry or delay corrections.

`agent.status`, `agent.config.*`, `agent.session.*`, `agent.run`, `agent.cancel` and
`agent_ask` run the on-platform agent when a provider is configured; otherwise a run answers
`agent_not_configured`. `POST /api/chat/stream` is `agent.run` as server-sent events for an
operator session. These need an operator session too:
`agent.session.rename {id,expected_version,title}` and `agent.session.clear {id,expected_version}` return the
conversation, `agent.session.delete {id,expected_version}` returns `{deleted:true,id}`, and
`agent.session.export {id}` returns the redacted transcript and tool log. Errors: `not_found`,
`version_conflict` (not export), `agent_busy` (clear, delete), `export_unavailable` (export).
`agent.session.list` entries add `title`, `message_count`, `last_activity` and `mutating_tool_call_count`.
The last assistant message of a turn with mutating calls has `changes_made` and `change_summary`; the `done`
and `error` events always have both. See
[the on-platform agent](docs/agent-sdk.md) for schemas and events. MCP uses
`garage_operation`, never a separate runner. Unknown key/enable fields fail validation.

### Agent context and tool timeline

`agent.context {}` is read-only and needs an operator session. It sends no provider request and does not touch
the hardware. Result:

| Field | Content |
|---|---|
| `direct_apply_enabled` | `true`: the agent applies changes without an approval step |
| `safety_guardrails` | List of `{id,label,value,unit,description}`; `unit` can be null |
| `quick_actions` | List of `{id,label,prompt,category}`: starter prompts that only read |
| `runtime_available`, `tool_count`, `tool_categories` | The agent's tools; categories are `{id,label,tool_count}`. Without a usable tool registry: `false`, `null`, `[]` |
| `agent` | `{state,inference_enabled,active_runs}`. `state` is `ready` or a reason such as `agent_not_configured` or `storage_invalid` |

The guardrails are fixed and this operation cannot change them:

| `id` | `value` | Meaning |
|---|---|---|
| `eq_cut_only` | 0 dB | Highest EQ gain |
| `limiter_always_on` | `true` | The protection limiter cannot be switched off |
| `measurement_ceiling` | -12 dBFS | Highest peak of a measurement signal |
| `identify_ceiling` | -20 dBFS | Highest peak of a speaker identification tone |
| `tweeter_highpass_floor` | 800 Hz | Lowest tweeter high-pass; the protection policy can demand a higher one |
| `play_cap` | 240 minutes | Longest playback; it cannot be extended |

`agent.run {id,expected_version,message,timeline?}`: with `timeline:true` the streamed tool events keep all
their fields and gain the ones below. Without it, or with `false`, the events are unchanged. A server without
`agent.context` refuses the argument, so send it only after `agent.context` has answered.

| Added field | `tool_call` | `tool_result` |
|---|---|---|
| `tool_call_id`, `tool_name` | Same as `id` and `name` | Same as `id` and `name` |
| `status` | `running` | `ok` or `error` |
| `duration_ms` | 0 | Already present without `timeline` |
| `arguments` | Redacted object; when long, `{truncated:true,text}` | The same |
| `result_summary` | Absent | Start of the redacted result or the error message, up to 240 characters |

Recognized credentials are redacted from these fields, from `summary`, and from the tool-call arguments that
`agent.session.get` and the other conversation results return.

### Acoustic history operations

Five agent harness operations store measured responses, compare two of them and report drift from a reference.
They never play sound, read hardware or change the DSP. They need an operator session; MCP uses
`garage_operation`. [Acoustic history](docs/acoustic-history.md) has the data model, rules and examples.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `acoustic.history` | | `limit` (1 to 64), `tag`, `include_bands` (default `false`) | `{reference_id,total,max_snapshots,snapshots}`, newest first. Each snapshot adds `band_count`; `bands` only when asked for |
| `acoustic.record` | `label`, `bands` | `tags`, `notes`, `source`, `topology`, `active_scene`, `dsp_summary`, `metrics`, `recorded_at`, `pin_as_reference` | The stored snapshot |
| `acoustic.compare` | `before_id`, `after_id` | | `{before_id,after_id,bands,rms_delta_db,mean_delta_db,max_shift_hz,max_shift_db,max_abs_shift_db,variance_before,variance_after,smoothness_improvement_pct,channel_imbalance_delta_db,sub_level_delta_db,headroom_delta_db,verdict,summary}` |
| `acoustic.pin_reference` | `snapshot_id` | | `{reference_id,snapshot}` |
| `acoustic.drift` | | `snapshot_id` (default: newest), `reference_id` (default: pinned, else earliest), `thresholds` | `{status,snapshot_id,reference_id,reference_is_pinned,comparison,thresholds,findings,recommended_actions,summary}` |

- `bands` is a list of 1 to 1024 `{freq_hz,db}`. A snapshot is `{id,recorded_at,label,tags,notes,source,topology,active_scene,dsp_summary,bands,metrics,pinned_reference}`.
- In a comparison `bands` is a list of `{freq_hz,before_db,after_db,delta_db}`, and `verdict` is `improved`,
  `regressed` or `neutral`. A delta is after minus before, and null when a snapshot lacks the metric.
- Drift `status` is `nominal`, `drift_detected` or `insufficient_data`. A finding is
  `{severity,metric,delta,threshold,explanation}` with severity `warning` or `critical`.
- `thresholds` may set `max_band_shift_db` (3.0), `channel_imbalance_db` (2.0), `sub_level_drop_db` (3.5),
  `headroom_drop_db` (3.0) and `smoothness_regression_pct` (25.0), each above 0.
- The history keeps 64 snapshots and never evicts the pinned one. Recognized credentials are redacted before
  a snapshot is stored.

Errors: `invalid_arguments` (schema), `invalid_request` (unusable values, no common frequency range, or a damaged
history file, which is never overwritten), `not_found` (unknown snapshot id), `storage_invalid` (the file cannot be
read or written).

### Fleet operations

Six agent harness operations keep a list of audio systems, check a profile bundle against them and log
rollouts. `fleet.plan_sync` is a dry run. None of them contacts a target, imports a bundle, plays sound or
changes the DSP. They need an operator session; MCP uses `garage_operation`.
[Fleet profiles](docs/fleet-profiles.md) has the rules and examples.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `fleet.targets` | | `tag` | `{total,max_targets,targets}` |
| `fleet.upsert_target` | `target` | | The stored target |
| `fleet.delete_target` | `target_id` | | `{deleted,target_id}`; the log keeps its entries |
| `fleet.plan_sync` | `bundle` (the document) | `target_ids` (1 to 32; default: all) | `{ok,bundle_name,digest,bundle_validation,targets,summary}`; for a refused bundle `{ok:false,bundle_validation,targets:[],summary}` |
| `fleet.history` | | `target_id`, `limit` (1 to 128, default 50) | `{total,max_events,events}`, newest first |
| `fleet.record_sync` | `target_id`, `bundle_digest`, `backup_id` (or null), `status` | `mode` (default `merge`), `bundle_name`, `notes` | `{event,target}` |

- A target is `{target_id,name,topology,has_subwoofer,tweeter_hpf_floor_hz,tags,notes,current_bundle_digest,last_drift_status,updated_at}`.
  The argument `target` takes the same fields without `updated_at`. `target_id` is always required, `name` and
  `topology` for a new target. An update keeps every field it does not name.
- `topology` is `2.0`, `2.1`, `biamp`, `sub_only` or `custom`. `tweeter_hpf_floor_hz` is 800 to 20000 or null.
  `last_drift_status` is `nominal`, `drift_detected`, `unknown` or null.
- A planned target is `{target_id,name,topology,status,reasons,sections,risk_notes,backup_recommended}`. `status`
  is `compatible`, `needs_review` or `incompatible`; a reason is `{code,message}`; `sections` has the number of
  records per bundle section. `summary` is `{compatible,needs_review,incompatible,total}`.
- Reason codes: `biamp_topology_mismatch` and `tweeter_highpass_below_floor` (incompatible),
  `non_biamp_layout_for_biamp_target`, `sub_content_without_subwoofer`, `target_drift_detected` and
  `already_synced` (needs review). `non_biamp_layout_for_biamp_target` means that the bundle has a 2.0, 2.1 or
  2.2 configuration (or an alias) and the target is `biamp`: it can feed tweeters without a high-pass. An
  incompatible reason always decides the status.
- A log entry is `{event_id,recorded_at,target_id,bundle_digest,bundle_name,backup_id,mode,status,notes}`. `mode`
  is `merge` or `replace`; `status` is `applied`, `failed`, `skipped` or `rolled_back`. `applied` sets the
  target's `current_bundle_digest`; `rolled_back` clears it if it is that digest. The log keeps 128 entries.
- Text with an address, a local or tailnet host name, a device path or a recognized credential is refused.

Errors: `invalid_arguments` (schema), `invalid_request` (refused values, a full registry, or a damaged file, which
is never overwritten), `not_found` (unknown target), `storage_invalid` (the file cannot be read or written, is a
link or is not private).

### Source routing operations

Nine agent harness operations keep the source routing rules and answer which one applies. A change is saved at
once, without a confirmation step. A rule is data: none of these applies a scene, sets a volume, plays sound or
changes the DSP. They need an operator session; MCP uses `garage_operation`.
[Source routing](docs/source-routing.md) has the rules, templates and examples.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `routing.list` | | | `{rule_count,enabled_count,max_rules,rules,conflict_count,conflicts,warnings}`; rules by priority, then id |
| `routing.get` | `rule_id` or `id` | | `{rule,warnings}` |
| `routing.upsert` | `rule` | | `{created,rule,warnings}` |
| `routing.delete` | `rule_id` or `id` | | `{deleted,rule_id,rule}`, with the rule that was removed |
| `routing.simulate` | `source` | `timestamp`, or `day` and `time` (default: now); `merge_safety_caps` (default `true`) | `{source,at_time,day,merge_safety_caps,matched_rules,winning_rule,effective_actions,safety_clamps,explanation}` |
| `routing.templates` | | | `{templates}`; each one is a complete rule |
| `routing.apply_template` | `template_id` | `overrides`, `replace` (default `true`) | `{template_id,created,rule,warnings}` |
| `routing.conflicts`, `routing.check_conflicts` | | | `{rule_count,enabled_count,conflict_count,conflicts}`; two names of one operation |

- `rule_id` and `id` are two names of one argument: give exactly one.
- A rule is `{id,name,enabled,priority,source,window,actions}`. `id`, `name`, `source` and `actions` are required.
  `routing.upsert` replaces a rule with the same id as a whole.
- `source` is `spotify`, `airplay`, `music_assistant`, `line_in`, `optical`, `bluetooth` or `any`. `priority` is 1
  to 1000 (default 100); the lowest number wins, then the lowest id. `window` is null or `{start_hhmm,end_hhmm,days}`.
- `actions` has at least one of `scene_id`, `max_volume_pct` and `default_volume_pct` (1 to 100),
  `max_play_minutes` (1 to 240, the 4-hour play cap), `cut_only_trim_db` (-24 to 0) and `notes`. A value outside
  these limits is refused, never clamped.
- `timestamp` is an ISO 8601 date and time. With an offset it is converted to the local time of the server. `day`
  is `mon` to `sun` and `time` is `HH:MM`; one that is missing is taken from the clock.
- In a simulation the strictest `max_volume_pct`, `max_play_minutes` and `cut_only_trim_db` of all matching rules
  apply, whichever rule wins; `safety_clamps` lists what that changed. `winning_rule` is null without a match.
- `overrides` takes the fields of a rule; `window` and `actions` are merged with the template by field. The result
  is checked like any other rule. With `replace` false an existing rule with that id is refused.
- A conflict is `{kind,severity,rule_ids,higher_rule_id,lower_rule_id,sources,summary,recommendation}` with kind
  `priority_tie` or `shadowed_rule`. A warning is `{code,rule_id,scene_id,message}` with code `unknown_scene`.
- The dashboard finds `routing.list` and `routing.conflicts` by name and calls them without arguments.

Errors: `invalid_arguments` (schema, which includes every limit above), `invalid_request` (a rule that is refused
for another reason, or an unusable timestamp), `not_found` (unknown rule or template), `already_exists`
(`replace` false), `storage_limit` (32 rules), `state_busy` (another program holds the state directory),
`storage_invalid` (the file is damaged, a link or not private; it is never overwritten).

### Target curve operations

Five agent harness operations keep target curves and plan cut-only EQ filters. A curve is saved at once. A plan is
only returned: `target.synthesize` stores nothing, applies nothing and plays no sound. They need an operator
session; MCP uses `garage_operation`. [Target curves](docs/target-curves.md) has the built-in curves and the method.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `target.list` | | | `{builtin_count,custom_count,max_custom,curves}`, built-in ones first |
| `target.get` | `curve_id` or `id` | | `{curve}` |
| `target.upsert` | `curve` | | `{created,curve}` |
| `target.delete` | `curve_id` or `id` | | `{deleted,curve_id,curve}`, with the curve that was removed |
| `target.synthesize` | `measurement`, and `target_curve` or `target_id` | `max_bands` (0 to 16, default 8), `min_freq_hz` (30), `max_freq_hz` (16000), `max_cut_db` (-12 to below 0, default -12), `min_peak_db` (0.1 to 24, default 1.5), `q_range` (two numbers from 0.5 to 10, default `[0.7,8]`), `sample_rate_hz` (44100 to 192000, default 48000), `reference_level_db`, `tweeter_floor_hz` (800 to 20000) | `{applied,target_id,alignment_offset_db,analysed_range_hz,sample_rate_hz,bands,before_rms_error_db,after_rms_error_db,improvement_db,max_peak_before_db,max_peak_after_db,predicted_curve,camilladsp_filters,safety_checks}` |

- `curve_id` and `id` are two names of one argument: give exactly one. Give exactly one of `target_curve` (a curve)
  and `target_id` (the id of a stored or built-in one).
- A curve is `{id,name,description,points}`; `description` is optional and results add `builtin`. `points` is a list
  of 2 to 256 `{freq_hz,db}` with increasing frequencies from 20 to 20000 Hz and levels from -18 to 12 dB. A target
  level above 0 dB is a shape to aim for and never becomes a boost.
- `measurement` is `{freqs_hz,db}` or `{bands:[{freq_hz,db}]}`, with 3 to 20000 points in increasing frequency.
  A snapshot of `acoustic.history` with its bands can be passed as it is.
- A band is `{freq_hz,gain_db,q,filter_type}`. `camilladsp_filters` previews the same bands as `Biquad`/`Peaking`
  filters. `applied` is always false.
- Safety: every gain is at or below 0 dB, and a `max_cut_db` of 0 or more is refused. With `tweeter_floor_hz` no
  filter is centred below it, and a floor below 800 Hz is refused; give it for the tweeter output of a bi-amplified
  system. The plan has no limiter, high-pass or level setting, so those of the running configuration stay.
  `safety_checks` is `{cut_only_verified,max_cut_db,band_count,max_combined_cut_db,tweeter_floor_preserved,limiter_preserved}`.
- Whatever applies a plan goes through the checks of the DSP tools, which include the limiter and the high-pass.

Errors: `invalid_arguments` (schema, which includes every limit above), `invalid_request` (an unusable curve,
measurement or frequency range), `not_found` (unknown curve), `builtin_protected` (a built-in curve cannot be
replaced or deleted), `storage_limit` (32 custom curves), `state_busy`, `storage_invalid` (as for source routing),
`safety_violation` (a computed filter failed the final check; no plan is returned).

### Audit report operations

Two agent harness operations check the stored state against the speaker-safety limits and return a report that can
be shared. They read the state files and change none of them, and they do not check the running system. They need an
operator session; MCP uses `garage_operation`. [Audit report](docs/audit-report.md) has the fields, the limits and
what is masked.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `audit.generate` | | `include_markdown` (default `true`) | `{share_safe,redactions_applied,status,score,report,markdown}` |
| `audit.export` | | `format` (`both`, `json` or `markdown`; default `both`), `filename`, `overwrite` (default `false`) | `{share_safe,redactions_applied,status,score,directory,files}` |

- `status` is `pass`, `warn` or `fail`; `score` is 0 to 100. `report` has the findings and `generated_at`.
- The limits checked include: EQ gain and trims at most 0 dB, the limiter on, a tweeter high-pass of at least 800 Hz,
  measurement level at most -12 dBFS, identify level at most -20 dBFS, and play time at most 240 minutes.
- Addresses, local host names, private paths and credentials are masked in every string, keys included. The finished
  report is scanned again. If a private value may remain, both operations fail and return or write nothing of it.
- `audit.export` writes `<filename>.json` and `<filename>.md` into `audit-reports` in the state directory (mode
  0700, files 0600). Each file is replaced as a whole. `files` is a list of `{name,bytes}`; no path of the host is
  returned.
- `filename` is 1 to 64 letters, digits, `_` or `-`, without an extension; the default has the time in UTC. A dot, a
  slash or a null byte is refused, so a name cannot leave the directory. Links are never followed.

Errors: `invalid_arguments` (schema, which includes the file name), `already_exists` (without `overwrite`),
`report_not_share_safe`, `storage_limit` (128 files), `storage_invalid` (the directory or a file is a link, not
private or cannot be written).

### Crossover operations

Three agent harness operations advise on crossovers and subwoofer alignment and check a plan. They compute only:
nothing is stored, applied or played, and `crossover.design` always returns `applied: false`. They need an operator
session; MCP uses `garage_operation`. [Crossover advisor](docs/crossover-advisor.md) has the method and the presets.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `crossover.topologies` | | | `{topologies,slopes,driver_presets,defaults,safety_bounds}` |
| `crossover.design` | `topology` | `main_driver`, `tweeter_driver`, `sub_driver`, `requested_main_sub_hz` and `requested_tweeter_hz` (above 0, to 20000), `slope` (default `LR4`), `sample_rate_hz` (8000 to 768000, default 48000), `main_distance_m` and `sub_distance_m` (above 0, to 100), `speed_of_sound_mps` (300 to 400, default 343), `measured_phase_diff_deg` (-360 to 360) | `{applied,topology,slope,sample_rate_hz,drivers,channels,crossovers,subsonic_hpf_hz,trims_db,junctions,camilladsp_filters,bands,safety_checks,safety_enforced,warnings,notes,response,polarity,sub_alignment,audit}` |
| `crossover.audit` | `plan` | | `{status,safe,violations,warnings}` |

- `topology` is `2.0`, `2.1`, `2.2`, `biamp-2way` or `biamp-2way-sub`. `slope` is `LR2`, `LR4`, `LR8`, `BW2` or `BW4`.
- A driver is the name of a preset or `{name,fs_hz,sensitivity_db,f_low_hz,f_high_hz}`; a sub also has `enclosure`
  (`sealed` or `ported`, required) and `port_tuning_hz` (required for a ported one). A missing value comes from the
  default preset with a warning, except `fs_hz`, which is never guessed. An argument for an output that the topology
  does not have is refused.
- Give both distances or neither; they need a topology with a sub. `speed_of_sound_mps` and `measured_phase_diff_deg`
  need the distances. Without them `sub_alignment` is null. With them it has, among others, `delay_source`,
  `total_delay_ms` (`{main,sub}`), `recommended_polarity` and `camilladsp_filters`.
- `polarity` is `normal` or `inverted` for each band, as the crossover needs it. The polarity in `sub_alignment` comes
  on top of it: two inversions cancel out, unless the phase was measured with the crossover active.
- Tweeter protection: the tweeter high-pass is at least 800 Hz and at least twice `fs_hz`. A lower
  `requested_tweeter_hz` is raised to that floor, never followed; `safety_enforced` says so. Without `fs_hz` only the
  800 Hz floor applies, with a warning.
- Other limits: every trim is at or below 0 dB, no delay is negative, and a ported sub gets a subsonic high-pass at 0.7
  times its port tuning. The limiter of the running configuration stays required.
- `crossover.design` audits its own plan and returns the result as `audit`. A plan that fails is not returned.
- `crossover.audit` takes any plan, also one made by hand. An unsafe plan is a result, not an error: `status` is `fail`,
  `safe` is false and `violations` lists the reasons in words. They include a tweeter high-pass that is missing, below
  the floor or less steep than 12 dB/octave, a gain or trim above 0 dB, a negative delay, an unknown topology or slope,
  a tweeter in a topology without one, and anything that cannot be read.
- A `pass` covers the plan only, not the running system. Whatever applies a plan goes through the checks of the DSP
  tools.

Errors: `invalid_arguments` (schema, which includes every limit above), `invalid_request` (drivers that cannot meet,
or arguments that do not go together), `safety_violation` (a computed plan failed its audit; no plan is returned).

### Room acoustics operations

Three agent harness operations predict room modes and boundary nulls and say what a measured peak or dip probably is.
They compute only: nothing is stored, applied or played. They need an operator session; MCP uses `garage_operation`.
[Room acoustics](docs/room-acoustics.md) has the method and its limits. Lengths are in metres.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `room.modes` | `length_m`, `width_m`, `height_m` (1 to 50) | `max_freq_hz` (20 to 1000, default 300), `rt60_s` (0.05 to 10, default 0.5), `speed_of_sound_mps` (300 to 400, default 343), `include_placement`, `front_wall_m`, `side_wall_m`, `listener_from_front_m` (0.05 to 50), `sub_count` (1 to 4, default 1) | `{dimensions_m,volume_m3,max_freq_hz,speed_of_sound_mps,lowest_mode_hz,mode_count,mode_counts,modes_truncated,modes,ratios,bonello,schroeder,axial_clusters,degenerate_modes,ratio_warnings,warnings,safety_rule,placement}` |
| `room.sbir` | `front_wall_m` (0.05 to 50) | `side_wall_m`, `floor_m`, `ceiling_m`, `speed_of_sound_mps` | `{speed_of_sound_mps,boundaries,coincidences,warnings,safety_rule,repositioning}` |
| `room.classify` | `measurement` | `length_m`, `width_m`, `height_m`, `max_freq_hz`, `rt60_s`, `front_wall_m`, `side_wall_m`, `floor_m`, `ceiling_m`, `speed_of_sound_mps`, `peak_threshold_db` (0.5 to 40, default 3), `dip_threshold_db` (-60 to -0.5, default -4) | `{analysed_range_hz,peak_threshold_db,dip_threshold_db,feature_count,counts,features,notes,safety_rule,cut_only_candidates,do_not_boost}` |

- A mode is `{label,indices,frequency_hz,kind,axis}` with kind `axial`, `tangential` or `oblique`. At most 5000 are
  listed; the counts include all. `ratios.in_bolt_area` and `bonello.passes` are the assessments; `bonello.passes` is
  null with fewer than two whole bands. `schroeder.rt60_source` is `given` or `default_estimate`.
- `placement` is `{dimensions_m,sub_count,suggestions,predicted_sbir,summary_markdown,safety_rule}`. It is there with
  `include_placement` true or with any of `front_wall_m`, `side_wall_m`, `listener_from_front_m` and `sub_count`;
  otherwise it is null. `include_placement` false together with one of these is refused.
- A boundary is `{boundary,distance_m,null_hz,reinforcement_hz}`. `repositioning` has one entry for each:
  `{boundary,distance_m,null_hz,action,do_not_boost,options,guidance}`. `options` has up to two `{distance_m,null_hz}`,
  the nearest closer and the nearest farther distance that keep a factor of 1.25 to the other distances. It can be
  empty, and it does not know the size of the room.
- `measurement` is the same as for `target.synthesize`. For `room.classify` give all three dimensions or none;
  `max_freq_hz` and `rt60_s` need them, and the other distances need `front_wall_m`. Without predictions a feature stays
  unexplained.
- A feature has `classification` `room_mode_peak`, `sbir_null`, `modal_null`, `unexplained_peak` or `unexplained_dip`,
  with `action`, `do_not_boost`, `match`, `confidence` and `guidance`.
- Safety: a null is never boosted. The `action` of every SBIR and modal null is `reposition_only`, that of an
  unexplained dip is `investigate_or_reposition`, and `do_not_boost` is true for all of them. The list `do_not_boost`
  has every dip. `cut_only_candidates` has only the peaks that a room mode explains, each with a `max_gain_db` of 0.

Errors: `invalid_arguments` (schema, which includes every limit above), `invalid_request` (an unusable measurement,
arguments that do not go together, a position outside the room, or a room with more than 500000 modes),
`safety_violation` (a dip without a safe action; no result is returned).

### Room decay operations

Three agent harness operations judge how long sound lasts in a room, compare two measurements and say what to change in
the room. They compute only: nothing is stored, applied or played, and `decay.treatment` always returns
`applied: false`. They need an operator session; MCP uses `garage_operation`. [Room decay](docs/room-decay.md) has the
method, the targets and the limits. Lengths are in metres and times in seconds.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `decay.analyze` | one of: `samples` with `sample_rate_hz`; `bands`; `length_m`, `width_m` and `height_m` (1 to 50) | `broadband` (with `bands`), `surface` (with the dimensions), `room_type` (default `garage`) | `{source,room_type,broadband,bands,skipped_bands,summary,target,echoes,room,notes,safety_rule}` |
| `decay.compare` | `before`, `after` | `room_type` (default: that of `before`) | `{room_type,verdict,broadband,bands,bass_ratio,treble_ratio,clarity,compliance,notes,safety_rule}` |
| `decay.treatment` | one of: `profile`; `samples` with `sample_rate_hz`; `bands`; the three dimensions | `broadband` (with `bands`), the three dimensions with any of the others, `surface` (with the dimensions), `room_type` | `{applied,room_type,source,summary,broadband,target,diagnoses,treatments,estimated_result,dsp_cut_only_candidates,physical_treatment_required,max_recommended_eq_gain_db,notes,safety_rule,safety_checks}` |

- `samples` is an impulse response of at most 1000000 numbers. The schema does not state that limit; more are refused
  with `invalid_request`. `sample_rate_hz` is 8000 to 384000.
- `bands` has a value for one or more of `63`, `125`, `250`, `500`, `1000`, `2000`, `4000` and `8000`. A value, like
  `broadband`, is an RT60 or an object with any of `edt_s`, `t20_s`, `t30_s`, `rt60_s`, `c50_db`, `c80_db` and `d50_pct`.
- `room_type` is `garage`, `living_room`, `studio_control`, `home_theater` or `workshop`. `surface` is `concrete`,
  `drywall`, `furnished`, `treated` or one absorption coefficient from 0.001 to 0.99; the default suits the room type.
- `source` is `impulse_response`, `octave_band_map` or `room_estimate`. An estimate has the Sabine and Eyring RT60 of
  every band in `room`; otherwise `room` is null. `echoes` is null without an impulse response.
- `profile`, `before` and `after` take a result of `decay.analyze` as it is, or an object with `samples` and
  `sample_rate_hz` or with `bands`.
- `verdict` is `improved`, `regressed`, `mixed` or `unchanged`, judged against the target: a room that becomes too dead
  has regressed. Only bands with an RT60 on both sides are compared; without one the comparison is refused.
- A treatment has `area_m2` and `estimated_impact` only with dimensions; without them `estimated_result` is null.
- Safety: no EQ boost is ever recommended. `max_recommended_eq_gain_db` is 0. `dsp_cut_only_candidates` has only bass
  bands that ring, each with a `max_gain_db` of 0 and a `suggested_gain_db` range from -6 to 0. Everything in
  `physical_treatment_required` has `eq_can_fix` false. The advice is checked once more before it is returned;
  `safety_checks` is `{cut_only_verified,max_eq_gain_db}`.

Errors: `invalid_arguments` (schema, which includes every limit above unless it says otherwise), `invalid_request` (an
unusable measurement or profile, or arguments that do not go together), `safety_violation` (advice that broke a safety
limit; none is returned).

### Schedule and sleep timer operations

Seven agent harness operations keep the quiet-hours rules and the stored sleep timer. A change is saved at once, without
a confirmation step. A rule and a timer are data: none of these stops or starts playback, sets a volume or applies a
scene. They need an operator session; MCP uses `garage_operation`. [Playback schedules](docs/playback-schedules.md) has
the rules and says what carries them out.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `schedule.list` | | `now`, `timezone` | `{rule_count,max_rules,rules,sleep_timer,timezone}` |
| `schedule.upsert` | `id`, `name`, `days`, `start_hhmm`, `end_hhmm` | `enabled` (default `true`), `max_volume_pct` (1 to 100), `scene_id`, `action` (default `cap_and_scene`) | `{created,rule,notes}` |
| `schedule.delete` | `id` | | `{deleted,id,rule}`, with the rule that was removed |
| `schedule.evaluate` | | `now`, `timezone` | `{applied,playback_started,evaluated_at,timezone,active_rules,sleep_timer,playback_action,playback_sources,volume_ceiling_pct,volume_sources,scene_id,scene_sources,scenes_not_used}` |
| `sleep_timer.set` | `duration_minutes` (1 to 240) | `action` (`pause` or `stop`, default `pause`), `reason` (1 to 200 characters), `now` | `{replaced,sleep_timer}` |
| `sleep_timer.status` | | `now` | `{active,sleep_timer,max_duration_minutes}` |
| `sleep_timer.clear` | | | `{cleared,was_active,removed}`, with the timer that was removed or null |

- `id` is 1 to 40 lower-case letters, digits, `_` or `-`, and starts with a letter or digit. `days` is `all` or a list of
  `mon` to `sun`. `start_hhmm` and `end_hhmm` are `HH:MM` and differ. `action` is `cap_and_scene` or `stop_playback`.
- `schedule.upsert` replaces a rule with the same id as a whole. `max_volume_pct` and `scene_id` may be null, so a rule
  of `schedule.list` can be saved again as it is. The scene must exist. `notes` says when a rule has no effect.
- The start of a window is included and its end is not. A window past midnight belongs to the day on which it starts.
- `now` is an ISO 8601 date and time with a UTC offset (default: the clock). `timezone` is an IANA name; the default is
  the zone of the application, else that of the host (`host_local`).
- `schedule.evaluate` always returns `applied: false` and `playback_started: false`. The lowest volume ceiling of the
  active rules counts, a stop wins over a pause, and the scene of the first active rule counts.
- A timer is `{duration_minutes,started_at,expires_at,action,reason,active,expired,remaining_seconds}`, with times in
  seconds since the epoch. There is one; a new one replaces it. An expired one stays until it is carried out or cleared.
- Safety: a timer is never longer than the 4-hour play cap. More than 240 minutes, 0 or less is refused, never clamped.
  With `now`, `sleep_timer.set` refuses a start in the future, which would outlast the cap, and a timer that is over
  already. No field of a rule can raise a volume or start playback.
- Rules and timer are in one private file (mode 0600) that is replaced as a whole. If a change fails, the previous file
  stays. The dashboard's `schedule_*` and `sleep_timer_*` tools use the same file.

Errors: `invalid_arguments` (schema, which includes every limit above unless it depends on two values),
`invalid_request` (a rule that is refused for another reason, or an unusable time or time zone), `not_found` (unknown
rule or scene), `storage_limit` (32 rules), `storage_invalid` (the file is damaged, not private or cannot be written; a
damaged file is never overwritten).

### Profile bundle operations

Four agent harness operations move listening scenes, DSP snapshots, room profiles and guided-tuning profiles between
systems. `bundle.import` stores records at once, without a confirmation step; the others write nothing. None of them
applies a configuration, changes the active scene or plays sound. They need an operator session; MCP uses
`garage_operation`. [Profile bundles](docs/profile-bundles.md) has the format, the safety rules and the rollback.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `bundle.export` | | `name` or `bundle_name` (1 to 120 characters, default `garage-audio-profile`) | `{bundle,counts,removed,omitted,warnings}` |
| `bundle.inspect` | `bundle` | | `{valid,bundle_name,digest,counts,safety_summary,errors,warnings}` |
| `bundle.diff` | `bundle` | | `{applied,bundle_name,digest,sections,skipped,warnings}` |
| `bundle.import` | `bundle` | `mode` (`merge` or `replace`, default `merge`) | `{changed,mode,backup_id,bundle_name,digest,changes,skipped,files,warnings,playback_touched}` |

- `name` and `bundle_name` are two names of one argument: give at most one. `bundle` is the document itself; a path is
  refused.
- `bundle.export` masks or removes host-specific values and lists where in `removed`, never the values. A stored record
  that is not valid or not safe is left out and listed in `omitted`.
- `bundle.inspect` takes any object. An invalid bundle is a result, not an error: `valid` is false, `errors` is a list of
  `{code,path,message}` and `safety_summary.violations` has every code. `bundle_name` is null if it is unusable or
  host-specific, and `digest` is null if it is not a SHA-256. `digest` is the one that the bundle states; it is right only
  without the error `digest_mismatch`.
- `bundle.diff` lists `added`, `updated`, `unchanged` and `removed_if_replace` for each section. It always returns
  `applied: false`.
- `merge` adds and updates. `replace` also deletes the records that the bundle does not have; look at
  `removed_if_replace` first. `changes` has `added`, `updated`, `unchanged` and `removed` for each section.
- Integrity: `digest` is the SHA-256 of the sections, so damage and edits are found. It is not a signature: someone who
  edits a bundle can calculate a new one. That is why the limits below are checked whatever the digest says.
- Safety: `bundle.diff` and `bundle.import` refuse a bundle as a whole for a gain or trim above 0 dB, a weakened limiter,
  protection or headroom, a tweeter high-pass below 800 Hz, a duration above 240 minutes, a volume ceiling outside 1 to
  100, or a host-specific field or value such as an address, a host name, a token or a private path.
- Backup: `bundle.import` first saves the previous files in `bundle-backups` in the state directory and returns the
  `backup_id`. Without a backup nothing is changed. If a write fails, the previous files are put back.
  `garage-audio bundle rollback` takes a finished import back. Without a change `backup_id` is null and nothing is written.

Errors: `invalid_arguments` (schema), `invalid_request` (a bundle that is refused, with the codes of
`bundle.inspect` in the requirements, or an unusable name), `safety_violation` (the same, for a safety limit or a
host-specific value), `storage_limit` (no room for the records), `state_busy` (another program holds the state
directory), `storage_invalid` (a stored file is damaged or not private, or the backup or a write failed).

### Multi-subwoofer operations

Three agent harness operations align 2 to 4 subwoofers for 1 to 6 seats, calculate the result of an alignment and check
a plan. They compute only: nothing is stored, applied or played, and they always return `applied: false`. They need an
operator session; MCP uses `garage_operation`. [Multi-subwoofer optimizer](docs/multisub-optimizer.md) has the method
and the limits. Lengths are in metres.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `multisub.optimize` | one of: `responses`; `preset`; `dimensions_m`, `subs_m` and `seats_m` | `dimensions_m` (with `preset`), `rt60_s` (without `responses`), `max_peq` (0 to 6, default 0), `ported_tuning_hz`, `sample_rate_hz` (default 48000) | `{applied,sample_rate_hz,source,subwoofers,shared_peq,subsonic_filters,before,after,improvement,camilladsp,notes,safety_rule,safety}` |
| `multisub.simulate` | as for `multisub.optimize` | `dimensions_m` and `rt60_s` as above, `alignment`, `shared_peq`, `sample_rate_hz` | `{applied,aligned,seat_std_db,flatness_std_db,spread_db,seat_spread_db,headroom_delta_db,summation_loss_db,sub_names,freqs_hz,mean_db,seats,notes}` |
| `multisub.audit` | `plan` | `ported_tuning_hz` | `{applied,status,safe,violations,warnings,checked_subwoofers,checked_peq_bands}` |

- `responses` is an object with `freqs_hz` (3 to 4096 increasing frequencies), `responses` (a list for each sub, with a
  curve for each seat) and optionally `sub_names`, `seat_names`, `source` and `room`. A curve has `mag_db` and
  `phase_deg`, or `re` and `im`. Without phase it is refused. Only points from 20 to 120 Hz count.
- `preset` is `garage_dual_corners`, `living_room_opposing` or `theater_quad_midpoints`, and has its own positions.
  `dimensions_m` is `[length,width,height]`: 1.5 to 20, 1.5 to 20 and 1.5 to 8. Every position in `subs_m` and `seats_m`
  is `[x,y,z]` inside the room. `rt60_s` is 0.05 to 10 s (default 0.5). A calculated room is an estimate; measure before
  relying on it.
- `ported_tuning_hz` is 10 to 80: one value for all subs, a list with a value or null for each, or an object by sub
  name.
- `alignment` is a list with an object for each sub (`delay_ms`, `polarity`, `trim_db`, `subsonic_hpf`, `peq`; what is
  missing is neutral) or a whole plan, which already has its `shared_peq`. `shared_peq` is at most 6 of
  `{type,freq_hz,gain_db,q}`, where `type` is `Peaking`. `aligned` is false if neither was given.
- `multisub.audit` takes any object. An unsafe plan is a result, not an error: `status` is `fail` instead of `pass`,
  `safe` is false and `violations` says why. What the plan says about its own safety is ignored.
- Safety: a delay is 0 to 25 ms, a trim and an EQ gain are -12 to 0 dB and polarity is `normal` or `inverted`. A ported
  sub always gets its subsonic high-pass, also in `before`. A null is never boosted. `multisub.optimize` checks its plan
  before it returns it, and `multisub.simulate` refuses an alignment outside these limits.

Errors: `invalid_arguments` (schema, which includes the numbers and list sizes above, but not what is inside
`responses`, `alignment`, `shared_peq` or `plan`), `invalid_request` (unusable responses, a position outside the room,
or arguments that do not go together), `safety_violation` (an unsafe alignment or `shared_peq`, or a plan that broke a
safety limit; no result is returned).

### Loudness operations

Three agent harness operations calculate loudness compensation for quiet listening and the headroom that a system has.
They compute only: nothing is stored, applied or played, and they always return `applied: false`. They need an operator
session; MCP uses `garage_operation`. [Loudness planner](docs/loudness-planner.md) has the method and the limits. Levels
are in dB SPL at the seat.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `loudness.contour` | `listening_spl_db` (45 to 85) | `reference_spl_db` (70 to 85, default 80), `strength` (0 to 1, default 0.75), `max_cut_db` (-24 to 0, default -12), `sample_rate_hz` (44100 to 192000, default 48000) | `{applied,listening_spl_db,reference_spl_db,strength,max_cut_db,sample_rate_hz,frequencies_hz,curve_db,max_gain_db,min_gain_db,level_change_1khz_db,filters,predicted_db,fit_rms_db,camilladsp_preview,notes}` |
| `loudness.budget` | | the budget arguments below | `{applied,inputs,distance_loss_db,speaker_summing_db,spl_1w_at_seat_db,continuous_power_limit_watts,max_continuous_spl_db,max_peak_spl_db,reachable_peak_spl_db,target_peak_spl_db,required_avg_watts,required_peak_watts,headroom_margin_db,thermal_margin_db,clipping_risk,thermal_overload_risk,required_attenuation_db,limiter_threshold_dbfs,safe_volume_trim_dbfs,guidance}` |
| `loudness.plan` | | `preset`, every argument of the other two | `{applied,preset,description,loudness,budget,headroom_with_loudness_db,notes,safety_rule,safety}` |

- The budget arguments are `sensitivity_db_1w1m` (70 to 115, default 88), `amp_power_watts` (above 0 to 100000, default
  100), `distance_m` (above 0 to 1000, default 3), `speaker_count` (1 or 2, default 2), `boundary_gain_db` (0, 3 or 6,
  default 0), `crest_factor_db` (6 to 20, default 12), `target_avg_spl_db` (40 to 120, default 78),
  `thermal_power_limit_watts` (above 0 to 100000, or null) and `pre_attenuation_db` (-60 to 0, default 0). Powers are
  per speaker.
- `preset` is `late_night`, `garage_background`, `focused_listening` or `workshop_moderate`. An argument wins over the
  preset. Without either, `loudness.plan` uses a `listening_spl_db` of 65, and `target_avg_spl_db` is the listening
  level.
- The curve keeps the tonal balance of the reference level (ISO 226) by lowering the midrange, not by raising the bass.
  At or above the reference level it is flat.
- A target that the system cannot reach is a result, not an error: `clipping_risk` or `thermal_overload_risk` is true,
  `guidance` says what to change, and in `loudness.plan` `safety.safe` is false. Look at `safety.safe` before using a
  plan.
- Safety: no gain, limiter threshold or volume trim is above 0 dB. This is checked once more before a result is
  returned. The levels are calculated, not measured.

Errors: `invalid_arguments` (schema, which includes every limit above), `invalid_request` (arguments that cannot be used
together), `safety_violation` (a result that broke a safety limit; none is returned).

### Zone sync operations

Three agent harness operations calculate the delays with which 2 to 16 zones are heard at the same time, from settings
or from measurements, and check a plan. They compute only: nothing is stored, applied or played, and they always return
`applied: false`. They need an operator session; MCP uses `garage_operation`. [Zone sync](docs/zone-sync.md) has the
method and the limits.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `sync.plan` | `zones` (2 to 16) | `mode` (default `music`), `adjacent_pairs` (at most 64), `sample_rate_hz` (8000 to 384000, default 48000) | `{applied,mode,sample_rate_hz,zone_count,anchor_zone_id,min_compensation_delay_ms,max_compensation_delay_ms,max_residual_error_ms,max_gain_db,anchor_latency_ms,group_latency_limit_ms,excessive_group_latency,zones,bleed_assessments,warnings,notes,safety_rule,safety}` |
| `sync.calibrate` | `reference_zone`, `measurements` (1 to 15 zones) | `unit` (`ms` or `samples`, default `ms`), `sample_rate_hz` | `{applied,reference_zone,unit,sample_rate_hz,zone_count,anchor_zone_id,min_compensation_delay_ms,max_compensation_delay_ms,max_residual_error_ms,max_gain_db,zones,warnings,notes,safety_rule,safety}` |
| `sync.audit` | `plan` | | `{status,passed,errors,warnings,checks,applied}` |

- A zone has a `zone_id` (1 to 64 characters) and optionally `name`, `description`, `preset`, `sample_rate_hz`,
  `network_jitter_ms`, `snapcast_buffer_ms`, `camilladsp_chunk_ms` or `chunksize`, `fir_taps`, `dac_latency_ms`,
  `acoustic_distance_m` and `adjacent_to`, a list of `{zone_id,doorway_distance_m}`. Null counts as not given, and
  without a preset a missing latency is 0. An unknown field is refused.
- A zone's `preset` is `snapcast_local`, `airplay2`, `spotify_connect`, `usb_dac_direct` or `bluetooth_sbc`. A given
  field wins over it. Presets are starting points, not measurements.
- `mode` is `music`, `video_lipsync` or `open_doorway`. A group latency above 500, 150 or 500 ms gives a warning.
  `adjacent_pairs` is a list of `{zone_a,zone_b,doorway_distance_m}`; `bleed_assessments` judges each doorway.
- `measurements` is an object with a list of offsets for each zone, or a list of objects with `zone_id` and exactly one
  of `offsets_ms`, `offsets_samples` and `offsets` (in `unit`). An offset says how much later than `reference_zone` a
  zone is heard; negative is earlier. A zone has 1 to 10000 offsets, each from -60000 to 60000 ms. The reference zone is
  not in it.
- `confidence` of a calibrated zone is `high`, `medium` or `low`, and `reference` for the reference zone. The delays
  come on top of those that were active during the measurement.
- `sync.audit` takes any object. A plan that fails is a result, not an error: `status` is `fail` instead of `pass`,
  `errors` says why and `checks` has the result of each group of limits.
- Safety: a zone is only ever delayed, by 0 to 1000 ms, the slowest zone by 0, and `max_gain_db` is 0. A plan that needs
  a longer delay is refused, never clamped. Use the CamillaDSP delay or the Snapcast latency of a zone, never both.

Errors: `invalid_arguments` (schema, which includes the list sizes and `sample_rate_hz`, but not what is inside a zone,
a pair, a measurement or `plan`), `invalid_request` (an unusable zone, pair or measurement, or a delay above 1000 ms),
`safety_violation` (a plan that broke a safety limit; none is returned).

### Gain staging operations

Three agent harness operations calculate the levels from a DAC through the amplifier to the listener, give every speaker
driver its own DAC channel, and check a plan. They compute only: nothing is stored, applied or played, and they always
return `applied: false`. They need an operator session; MCP uses `garage_operation`.
[Gain staging planner](docs/gain-staging.md) has the method and the limits.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `gain_staging.analyze` | | the level arguments below | `{applied,schema_version,inputs,dac_output,amp_interface,noise_floor,recommendations,warnings}` |
| `gain_staging.matrix` | | `topology` (default `stereo`), `dac_channels` (2 to 18, default 2), `channel_map`, `channel_trims_db`, `index_base` (0 or 1, default 0), `multi_zone_count` (2 to 9, default 2), `tweeter_hpf_hz` (800 to 20000) | `{applied,schema_version,topology,dac_channels,index_base,channel_indexing,tweeter_hpf_hz,channels,tweeter_protection,camilladsp_preview,warnings}` |
| `gain_staging.audit` | `plan` | | `{applied,status,checks,violations,warnings}` |

- The level arguments are `dac_preset`, `dac_max_vrms` (0.000001 to 100), `dac_max_dbu` (-60 to 40),
  `dac_dynamic_range_db` (above 0 to 150), `digital_trim_db` (-200 to 0, default 0), `limiter_ceiling_db` (-200 to 0,
  default -1), `analog_pad_db` (-200 to 0, default 0), `amp_input_sensitivity_vrms` (0.000001 to 100, default 1.4),
  `amp_gain_db` (0 to 100, default 26), `speaker_sensitivity_db_1w1m` (above 0 to 130, default 88),
  `speaker_impedance_ohm` (above 0 to 10000, default 8) and `distance_m` (above 0 to 1000, default 2.5).
- `dac_preset` is `usb_dongle_1vrms`, `consumer_2vrms` (the default), `balanced_pro_4dbu` or `studio_interface_16dbu`.
  `dac_max_vrms` or `dac_max_dbu` wins over its level. Both together are refused unless they agree.
- A DAC that overdrives the amplifier is a result, not an error: `amp_interface.clips_amp_before_0dbfs` is true, and
  `warnings` and `recommendations` say what to change. The noise is calculated, not measured.
- `topology` is `stereo`, `2.1`, `2.2`, `biamp_2way`, `biamp_2way_sub` or `multi_zone`; only the last takes
  `multi_zone_count`. `channel_map` is an object with a channel for every role, counted from `index_base`. Without it
  the roles take the first channels in order. `channel_trims_db` is an object with a trim of -200 to 0 dB for any of
  the roles. The result always counts from 0; `dac_channel_1based` is there for labels.
- `tweeter_hpf_hz` only states the high-pass that protects the tweeters. `camilladsp_preview` does not contain one.
- `gain_staging.audit` takes any object: a result of the other two, or both as `{analysis,matrix}`. An unsafe plan is a
  result, not an error: `status` is `fail` instead of `pass`, `violations` says why and `checks` has the result of each
  group of limits. An analysis in which the DAC overdrives the amplifier fails too.
- Safety: no trim, pad, limiter ceiling or mixer gain is above 0 dB. A subwoofer gets each of its two inputs 6.02 dB
  lower, and a tweeter channel always demands a high-pass of at least 800 Hz. This is checked once more before a result
  is returned.

Errors: `invalid_arguments` (schema, which includes the numbers above, but not what is inside `channel_map`,
`channel_trims_db` or `plan`), `invalid_request` (levels that contradict each other, too few DAC channels, or an
unusable map or trim), `safety_violation` (a result that broke a safety limit; none is returned).

### Microphone check operations

Three agent harness operations check a microphone calibration, a sweep and a set of sweeps before a correction is built
on them. They judge only the values they are given: nothing is stored, applied, played or recorded, no file is read, and
they always return `applied: false`. They need an operator session; MCP uses `garage_operation`.
[Measurement QA](docs/measurement-qa.md) has the checks and the limits.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `mic_check.calibration` | one of: `calibration_text`; `points` | `expected_orientation` (`0deg` or `90deg`) | `{applied,schema_version,ok,verdict,summary,checks,violations,warnings,recommendations}` |
| `mic_check.sweep` | `sweep` | | `{applied,schema_version,ok,verdict,safety_violation,label,metrics,band_snr_db,checks,violations,warnings,recommendations}` |
| `mic_check.session` | `sweeps` (2 to 16) | one of: `calibration_text`; `calibration_report` | `{applied,schema_version,ok,ready_for_peq,verdict,safety_violation,sweep_count,repeatability,outlier_sweeps,sweep_reports,calibration_verdict,violations,warnings,recommendations}` |

- `calibration_text` is the contents of a calibration file, at most 262144 characters and 256 in a line. A path is not
  opened; it is text without calibration points, which fails.
- `points` is a list of `{freq_hz,offset_db}` or `[freq_hz,offset_db]`, each optionally with `phase_deg` as the third
  value. Points have no heading, so their orientation is not known: with `expected_orientation` they give a warning.
- A sweep has `playback_level_dbfs` and `peak_input_dbfs`, and optionally `noise_floor_dbfs`, `loopback_drift_ms`,
  `timing_jitter_ms`, `thd_pct`, `label` (at most 64 characters) and `bands`. `bands` is an object with `sub_bass`,
  `bass`, `mid` or `treble`, each with `signal_db` and `noise_db` together, `snr_db` or `level_db`.
- `calibration_report` is a result of `mic_check.calibration`. Its verdict is taken as it is, not checked again.
- What fails a check is a result, not an error: `verdict` is `pass`, `warn` or `fail`, `ok` is false only for `fail`,
  and `violations` and `recommendations` say why and what to do. A check without its value is `skipped`, never passed.
  Look at `ready_for_peq` before building a correction on a session.
- Safety: a sweep played above -12 dBFS always fails, with `safety_violation` true, also for its session. No argument
  raises this ceiling.

Errors: `invalid_arguments` (schema, which includes the number of sweeps, but not what is inside a sweep, a point or
`calibration_report`), `invalid_request` (an unusable value in one of these, text that is too long, or not exactly one
calibration where one is needed), `safety_violation` (a result marked as applied; none is returned).

### Amplifier matching operations

Three agent harness operations match one amplifier channel to its speakers and its speaker cable, and check a proposed
system. They compute only: nothing is stored, applied or played, and they always return `applied: false`. They need an
operator session; MCP uses `garage_operation`.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `amp_match.evaluate` | `amplifier`, `speakers` (1 to 32) | `wiring` (default `parallel`), `speakers_per_string` (2 to 32, default 2), `cable`, `distance_m` (0.1 to 1000, default 2.5), `target_spl_db` (30 to 140), `crest_factor_db` (0 to 30, default 12), `room_gain_db` (0 to 12, default 0) | `{applied,schema_version,ok,verdict,inputs,load,power,spl,cable,checks,violations,warnings,recommendations}` |
| `amp_match.cable_loss` | `awg` (10 to 22), `length` (one way, above 0 to 1000 m) | the cable arguments below | `{applied,schema_version,ok,verdict,cable,checks,violations,warnings,recommendations}` |
| `amp_match.audit` | `plan` | | `{applied,schema_version,ok,verdict,checks,violations,warnings,recommendations}` |

- `amplifier` has `min_rated_impedance_ohm` (0.5 to 8) and `rated_power_8ohm_w`, `rated_power_4ohm_w` or both, for one
  channel. Optional are `name` and either `damping_factor` with `damping_reference_ohm` (default 8) or
  `output_impedance_ohm`. A damping factor of 100 is assumed without them.
- A speaker has `nominal_impedance_ohm`, `rms_power_w` and exactly one of `sensitivity_db_1w1m` and
  `sensitivity_db_2v83_1m`. Optional are `name`, `count` (default 1, at most 64 speakers in all), `min_impedance_ohm`
  (assumed: 0.8 times nominal), `max_impedance_ohm` (assumed: 4 times nominal) and `peak_power_w` (assumed: twice
  `rms_power_w`).
- `wiring` is `series`, `parallel` or `series_parallel`. Only the last takes `speakers_per_string`: so many speakers, in
  the order of the list, are in series, and those strings are in parallel.
- `cable` has `awg` and `length`, and optionally `length_unit`, `conductor_material`, `target_loss_db` and
  `target_resistance_pct`, as below. It is one run that carries the whole load. Without it `cable` in the result is null.
- The cable arguments are `length_unit` (`m`, the default, or `ft`), `conductor_material` (`copper`, the default, or
  `cca`), `load_impedance_ohm` (0.1 to 1000, default 8), `load_min_impedance_ohm`, `load_max_impedance_ohm`,
  `amp_damping_factor` (0.1 to 100000) with `damping_reference_ohm`, or `amp_output_impedance_ohm` (0.00001 to 100),
  `target_loss_db` (0.01 to 3, default 0.5) and `target_resistance_pct` (0.1 to 40, default 5).
- `cable.recommended_awg` is the thinnest gauge that stays within both targets, or null if even 10 AWG does not. Whether
  a cable gets hot is not checked.
- The power follows the two ratings between 4 and 8 ohm. Above them the voltage stays the same, below them the current:
  more current than at the lowest rating is never assumed. Speakers add up by power, 3 dB for two equal ones.
- `amp_match.audit` takes any object: the arguments of `amp_match.evaluate`, or its result. Everything is calculated
  again, and a result that differs from its own `inputs` fails. A plan that cannot be read fails too.
- An unsafe system is a result, not an error: `verdict` is `pass`, `warn` or `fail`, `ok` is false only for `fail`, and
  `violations` and `recommendations` say why and what to do. A check without its value is `skipped`, never passed.
- Safety: a load whose minimum impedance is below `min_rated_impedance_ohm` always fails. So does more than 4 times the
  continuous rating of a speaker, a target level whose average alone is too much for the speakers or the amplifier, and
  a cable that is over its target and loses more than 3 dB.

Errors: `invalid_arguments` (schema, which includes the numbers above that are arguments, but not what is inside
`amplifier`, a speaker, `cable` or `plan`), `invalid_request` (an unusable value in one of the first three, or values
that contradict each other), `safety_violation` (a result marked as applied; none is returned).

### Room treatment operations

Three agent harness operations estimate what acoustic panels and bass traps do to a room, and check a proposed
treatment. They compute only: nothing is stored, applied or played, and they always return `applied: false`. They need
an operator session; MCP uses `garage_operation`.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `treatment.porous` | `thickness_mm` (5 to 600), and one of: `preset`; `flow_resistivity_pa_s_m2` (1000 to 200000) | `air_gap_mm` (0 to 1000, default 0), `frequencies_hz` (1 to 64 numbers of 20 to 20000) | `{applied,schema_version,ok,verdict,inputs,material,model,quarter_wave_hz,nrc,octave_bands,absorption,checks,violations,warnings,recommendations}` |
| `treatment.plan` | `room_dimensions_m` | `baseline_rt60_s` (0.1 to 15), `target_rt60_s` (0.1 to 5), `surface_preset` (default `garage_concrete`), `panels` (at most 32), `bass_traps` (at most 32), `target_mode_hz` (20 to 300) | `{applied,schema_version,ok,verdict,inputs,room,rt60,treatment,target,checks,violations,warnings,recommendations}` |
| `treatment.audit` | `plan` | | `{applied,schema_version,ok,verdict,checks,violations,warnings,recommendations}` |

- `preset` is `mineral_wool_45kg`, `mineral_wool_60kg`, `rigid_fiberglass_48kg`, `rigid_fiberglass_96kg`,
  `recycled_cotton_40kg` or `melamine_foam_10kg`. `material` in the result is its description, or null without a preset.
- `octave_bands` (63 to 4000 Hz) and `absorption` (at `frequencies_hz`, by default 21 from 50 to 5000 Hz) have
  `{frequency_hz,alpha_normal,alpha_random,in_delany_bazley_range}`. Both alphas are 0 to 1, from the model of Miki
  for a panel in front of a hard wall. `nrc` is the mean of `alpha_random` at 250 to 2000 Hz, rounded to 0.05.
- `room_dimensions_m` is `[length, width, height]` or an object with `length_m`, `width_m` and `height_m`, each 1 to 50.
- `surface_preset` is `garage_concrete`, `drywall_workshop` or `treated_studio`. `baseline_rt60_s` is a measured RT60 at
  500 and 1000 Hz; the preset then only gives the shape over the bands.
- A panel has `thickness_mm`, either `preset` or `flow_resistivity_pa_s_m2`, and optionally `air_gap_mm`. A bass trap has
  `trap_type` (`membrane`, the default, or `helmholtz`), `target_hz` (20 to 300, default `target_mode_hz`), `depth_mm`
  (10 to 1000), and `panel_mass_kg_m2` (0.5 to 50) for a membrane or `perforation_pct` (0.05 to 30), `hole_diameter_mm`
  and `panel_thickness_mm` (each 1 to 50) for a Helmholtz trap. A missing size is worked out from the target.
- Panels and traps both have either `area_m2` (0.01 to 100) or `width_m` and `height_m` (0.05 to 20), for one piece.
  Optional are `count` (1 to 500, default 1), `name`, `placement` (`wall`, the default, `ceiling` or `corner`), and true
  or false for `fire_rated` (default: that of the preset), `blocks_egress`, `blocks_ventilation`, `blocks_electrical`
  and `near_heat_source`.
- `rt60.bands` has the Sabine and Eyring RT60 of every octave band from 63 to 4000 Hz, before and after. The Eyring
  values are judged. `treatment.coverage_pct` is the share of the walls and the ceiling that is covered.
- `treatment.audit` takes any object: the arguments of `treatment.plan`, or its result. Everything is calculated again,
  and a result that differs from its own `inputs` fails. A plan that cannot be read, or without panels and traps, fails
  too.
- An unsafe treatment is a result, not an error: `verdict` is `pass`, `warn` or `fail`, `ok` is false only for `fail`,
  and `violations` and `recommendations` say why and what to do. A check without its value is `skipped`, never passed;
  the audit warns if the clearance is not stated for every panel and trap.
- `fail`: something blocks an exit, a vent or electrical equipment; a material without a known fire rating is near a
  heat source; more than 100 % coverage; an absorber deeper than half of the smallest room dimension.
- `warn`: a material that is not fire-rated or whose rating is not known, or anything near a heat source; an RT60 below
  0.20 s in any band; an RT60 at 125 and 250 Hz of more than 1.5 times that at 500 to 2000 Hz; only panels that are too
  thin for bass; more than 60 % coverage; an RT60 more than 20 % from the target; a room mode that nothing absorbs; an
  unusual thickness or a trap that misses its target.

Errors: `invalid_arguments` (schema, which includes the numbers above that are arguments, but not what is inside
`room_dimensions_m`, a panel, a bass trap or `plan`), `invalid_request` (an unusable value in one of the first three, not
exactly one of `preset` and `flow_resistivity_pa_s_m2`, or a trap size that cannot reach its target), `safety_violation`
(a result marked as applied; none is returned).

### DSP configuration lint operations

Three agent harness operations judge a CamillaDSP configuration, show what it does to the signal, and compare two of
them. They compute only: nothing is stored, applied or played, and they always return `applied: false` and
`live_sound_changed: false`. They need an operator session; MCP uses `garage_operation`.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `dsp_lint.check` | `config` | `sample_rate_hz` (8000 to 768000, default 48000), `speaker_mode`, `tweeter_channels` (1 to 64), `tweeter_hpf_floor_hz` (800 to 20000, default 800), `ported_sub_channels` (1 to 64), `port_tuning_hz` (5 to 200), `max_gain_db` (-60 to 12, default 0) | `{applied,live_sound_changed,schema_version,ok,safe,verdict,inputs,sample_rate_hz,sample_rate_source,channels,checks,violations,warnings,recommendations}` |
| `dsp_lint.chain_response` | `config` | `sample_rate_hz`, `frequencies_hz` (default: third octaves) | `{applied,live_sound_changed,schema_version,ok,complete,sample_rate_hz,sample_rate_source,frequencies_hz,channels,warnings}` |
| `dsp_lint.diff` | `before_config`, `after_config` | those of `dsp_lint.check` | `{applied,live_sound_changed,schema_version,ok,verdict,inputs,safer_or_equal,before_verdict,after_verdict,max_boost_delta_db,max_cut_delta_db,channels,changes,new_violations,resolved_violations,checks,violations,warnings,recommendations}` |

- A configuration is an object as CamillaDSP 4 reads it, with `devices`, `filters`, `mixers` and `pipeline`, or
  `{"config": {...}}` around it. `devices.samplerate` wins over `sample_rate_hz`, and `sample_rate_source` says which
  was used. The volume fader of CamillaDSP is not part of a configuration and is not counted.
- `speaker_mode` is `stereo`, `2.1`, `2.2` or `biamp`. A channel is the number of an output from 0, or its label.
- `channels` has only the outputs that get a signal. Paths from the same capture channel are added with their phase, and
  different capture channels with their magnitudes: the highest gain a steady tone can get. The sweep goes from 1 Hz to
  0.49 times the sample rate, finer around peaks, and includes 0 Hz and half the sample rate.
- `dsp_lint.check` fails for: a configuration, filter or mixer that is not valid; coefficients that are not finite; an
  unstable filter; an output above `max_gain_db` at any frequency; an output without a limiter, or with a ceiling above
  0 dBFS; a negative delay; a tweeter without a high-pass at `tweeter_hpf_floor_hz` or higher; a ported subwoofer
  without one at 0.65 times `port_tuning_hz` or higher, or without `port_tuning_hz`; and a filter in use that cannot be
  evaluated. A boost that the headroom covers is a warning.
- With `biamp` and no `tweeter_channels`, the tweeters are guessed from the filters, and the verdict is at best `warn`.
  Name them, so that a missing high-pass cannot go unnoticed.
- A channel of `dsp_lint.chain_response` has `magnitude_db` and `phase_deg` (wrapped, with the delays) at
  `frequencies_hz`, and `peak_gain_db`, `min_gain_db`, `dc_gain_db`, `nyquist_gain_db` and `band_summary_db`, the highest
  gain in each octave. What cannot be evaluated is listed in `unevaluated`; `complete` and `ok` are then false.
- A delta of `dsp_lint.diff` is after minus before in dB. `max_boost_delta_db` is the largest rise, `max_cut_delta_db`
  the largest fall; both are null if one of the two cannot be evaluated. `safer_or_equal` needs no rise, no new
  violation, no worse verdict and no higher limiter ceiling. `verdict` is `fail` if `after_config` fails.
- An unsafe or unusable configuration is a result, not an error: `verdict` is `pass`, `warn` or `fail`, `ok` is false
  only for `fail`, and `violations` and `recommendations` say why and what to do. Only `dsp_lint.chain_response` refuses
  a configuration that is not valid.

Errors: `invalid_arguments` (schema, which includes the numbers above that are arguments, but not what is inside a
configuration), `invalid_request` (a frequency too high for the sample rate, a channel that is both a tweeter and a
ported subwoofer, or a configuration that has no response), `safety_violation` (a result marked as applied; none is
returned).

The commands `garage-audio dsp-linter check`, `response` and `diff` do the same with one JSON file, or `-` for the standard
input: an object with the configuration or configurations and the options, named like these arguments. `garage-audio
lint-dsp` gives the same results, but takes the configuration as a file and the options as options of the command. Both are
read-only. Exit status of both: 0 for the verdict `pass` or `warn` or a complete response, 1 for the verdict `fail`, a
response that is not complete, a configuration that has no response or an input that cannot be read, 2 on a usage error or
a refused value.

### Speaker coverage operations

Three agent harness operations estimate where aimed speakers can be heard clearly in a garage, and check a proposed
plan. They compute only: nothing is stored, applied or played, and they always return `applied: false` and
`live_sound_changed: false`. They need an operator session; MCP uses `garage_operation`.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `coverage.evaluate` | `room`, `speakers` (1 to 8), `zones` (1 to 12) | | `{applied,live_sound_changed,schema_version,ok,verdict,inputs,room,speakers,zones,adjustments,projected,max_recommended_gain_db,checks,violations,warnings,recommendations}` |
| `coverage.coverage_map` | `room`, `speakers` | `zones`, `grid_x` and `grid_y` (2 to 20, default 10), `listener_height_m` (0.2 to 3, default 1.2) | `{applied,live_sound_changed,schema_version,ok,verdict,inputs,grid,cells,zones,summary,max_recommended_gain_db,checks,violations,warnings,recommendations}` |
| `coverage.audit_plan` | `plan` | | `{applied,live_sound_changed,schema_version,ok,verdict,evaluation_verdict,checks,violations,warnings,recommendations}` |

The argument schemas are flat: `room` and `plan` are `{"type": "object"}`, `speakers` and `zones` are
`{"type": "array", "items": {"type": "object"}}` with the lengths above. What is inside is checked by the operation,
which refuses unknown fields, booleans as numbers and numbers that are not finite:

| Object | Required | Optional |
|---|---|---|
| `room` | `length_m`, `width_m` (1 to 50), `height_m` (1.8 to 12) | one of: `rt60_s` (0.1 to 15); `surface_class` (`concrete`, `drywall`, `furnished` or `treated`) |
| a speaker | `name`, `type` (`piston`, `waveguide` or `horn`), `x_m`, `y_m`, `z_m`, `azimuth_deg` (-180 to 180), `elevation_deg` (-90 to 90) | `level_db` (-40 to 0), `delay_ms` (0 to 50) |
| a `piston`, also | `woofer_diameter_mm` (50 to 500), `tweeter_diameter_mm` (10 to 200), `crossover_hz` (300 to 8000) | |
| a `waveguide` or `horn`, also | `horizontal_deg`, `vertical_deg` (10 to 180, the full angles), and one of: `di_db` (0 to 25); `q` (1 to 316) | `pattern_control_hz` (250 to 8000, default 1000) |
| a zone | `name`, `x_m`, `y_m`, `ear_height_m` (0.2 to 3) | `primary`; if no zone is primary, all are |
| `plan` | `room`, `speakers`, `zones` | `adjustments`, `eq`, `claimed`, `schema_version`, `applied` and `live_sound_changed` (only `false`) |

- Positions are metres from a floor corner: x along the length, y along the width, z up. Azimuth 0 looks along x and 90
  along y; a speaker that is tilted down has a negative elevation. Everything must be inside the room, names must
  differ, and two positions must be at least 0.1 m apart.
- Levels are relative to 1 m on the axis of a speaker without a cut. Bands are the octaves from 250 to 8000 Hz; single
  numbers are means over 500 to 4000 Hz. `level_db` never goes above 0.
- A piston beams by its size, the woofer below `crossover_hz` and the tweeter from it up. A waveguide or horn is 6 dB
  down at half its nominal angle. Without `rt60_s` and `surface_class`, bare concrete is assumed, with a warning.
- A zone has `direct_db`, `spl_db`, `hf_drop_4khz_db`, `direct_to_reverberant_db`, `clarity_c50_db`, `intelligibility`
  (`high`, `moderate`, `reverberant` or `poor`), `strongest_speaker`, `bands`, `paths` (one for each speaker, with
  distance, angles and arrival) and `interference`.
- `interference` lists pairs of speakers that arrive 1 to 35 ms apart and within 10 dB: `severe` within 3 dB, `comb`
  otherwise, or `aligned` if the nearer one is delayed to arrive 5 to 20 ms after the other.
- An entry of `adjustments` is `{speaker,toe_in_delta_deg,downward_tilt_delta_deg,mounting_height_m,delay_fill_ms,reasons}`,
  with null for what stays. A positive toe-in turns counter-clockwise from above. `delay_fill_ms` replaces `delay_ms`.
  `projected` is what all of them together give, or null. No operation suggests a gain: `max_recommended_gain_db` is 0.
- `cells` of a map are ordered by `row` (y), then `column` (x), and have
  `{row,column,x_m,y_m,spl_db,direct_db,hf_drop_4khz_db,direct_to_reverberant_db,spot}`. `spot` is `dead` (6 dB below the
  median, or more than 12 dB lost at 4 kHz), `hot` (6 dB above it) or null.
- `coverage.evaluate` fails for a speaker less than 0.1 m below the ceiling, less than 0.15 m above the floor or in the
  way of a person, and for a primary zone with severe comb filtering or more than 12 dB lost at 4 kHz.
- `coverage.audit_plan` takes any object: a plan, or a result of `coverage.evaluate`. It makes the `adjustments` and
  calculates everything again. It fails for whatever fails there, a refused value, `applied: true`, an entry of `eq`
  (`{speaker,freq_hz,gain_db,q}`) above 0 dB, and a part of `claimed`, or of a result, that differs from the calculation.
- An unsafe or unsuitable layout is a result, not an error: `verdict` is `pass`, `warn` or `fail`, and `ok` is false only
  for `fail`.

Errors: `invalid_arguments` (schema, which includes the numbers above that are arguments, but not what is inside an
object), `invalid_request` (a refused value inside one, except in `plan`), `safety_violation` (a result marked as
applied; none is returned).

### Stereo imaging operations

Three agent harness operations find the early reflections of two speakers in a rectangular room, compare both channels
at the seat, and check such a report. They compute only: nothing is stored, applied or played, and they always return
`applied: false` and `live_sound_changed: false`. They need an operator session; MCP uses `garage_operation`.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `imaging.early_reflections` | `room`, `speakers`, `listener` | `workbench_height_m` (0.05 to 12), `absorption`, `speed_of_sound_mps` (300 to 400, default 343) | `{applied,live_sound_changed,schema_version,report_type,inputs,speed_of_sound_mps,absorption_used,reflections,prioritized,verdict,summary,warnings,notes,safety_rule}` |
| `imaging.stereo_symmetry` | `room`, `speakers`, `listener` | `absorption`, `speed_of_sound_mps` | `{applied,live_sound_changed,schema_version,report_type,inputs,speed_of_sound_mps,direct_paths_m,delta_d_lr_m,itd_ms,ild_db,earlier_speaker,louder_speaker,stereo_angle_deg,ideal_angle_deg,angle_ok,sidewall_delays_ms,delta_t_sidewall_diff_ms,sidewall_levels_db,sidewall_level_diff_db,phantom_center,recommended_delay_ms,recommended_trim_db,seat_offset_cm,verdict,warnings,recommendations,safety_rule}` |
| `imaging.audit_plan` | `plan` | | `{applied,live_sound_changed,schema_version,ok,safe,checks,violations,warnings}` |

The argument schemas are flat: `room`, `speakers`, `listener`, `absorption` and `plan` are `{"type": "object"}`. What is
inside is checked by the operation, which refuses unknown fields, booleans as numbers and numbers that are not finite:

| Object | Required | Optional |
|---|---|---|
| `room` | `length_m`, `width_m` (1.5 to 30), `height_m` (1.8 to 12) | |
| `speakers` | `left`, `right`, each with `x_m`, `y_m`, `z_m` | |
| `listener` | `x_m`, `y_m`, `z_m` | |
| `absorption` | | `left_wall`, `right_wall`, `front_wall`, `back_wall`, `floor`, `ceiling`, `workbench` (each 0 to 1) |

- Positions are metres: x along the width from the left wall, y along the length from the front wall behind the
  speakers, z up. They are at least 0.05 m from every surface, and speakers and seat are more than 0.3 m apart. The left
  speaker has the smaller x and the listener the largest y. `workbench_height_m` must also be 0.05 m below the ceiling.
- An entry of `reflections` is the first reflection of one speaker at one surface: `delay_ms` after the direct sound,
  `relative_level_db` (null if fully absorbed), `mirror_point`, `f_null_1_hz`, `haas_zone` and more. `prioritized` lists
  those within 20 ms and at -15 dB or more, the loudest first, each with `recommendations` for treatment.
- `itd_ms` is positive if the right speaker arrives first, `ild_db` if the left one is louder, and `seat_offset_cm`
  towards the right wall; it is null if no seat at this distance is equally far from both speakers.
- `recommended_delay_ms` (0 or more) and `recommended_trim_db` (0 or less), by speaker, replace moving the seat. Do not
  combine the two. A comb filter null is never boosted.
- These two reports have no `ok`: they describe and cannot fail. `verdict` is `comb_filtering_risk`,
  `early_reflections_present` or `well_controlled` for the reflections, and `symmetric`, `slightly_asymmetric` or
  `asymmetric` for the symmetry.
- `imaging.audit_plan` takes a report of the other two, or an object that holds it as `report`, `analysis`, `evaluation`,
  `early_reflections` or `stereo_symmetry`, and calculates it again from its `inputs`. `checks` maps each check to
  `{ok,message}`. Whatever is missing, malformed, unsafe or different is a violation with `ok: false`, not an error.

Errors: `invalid_arguments` (schema, which includes the ranges of the two numbers), `invalid_request` (a refused value
inside an object, or a workbench too high for the room; never for what is in `plan`), `safety_violation` (a result that
is marked as applied or suggests a boost or a negative delay; none is returned).

### Phase and polarity operations

Three agent harness operations estimate how two channels add up around a crossover, compare the group delay of a filter
chain with what is audible, and check such a plan. They compute only: nothing is stored, applied or played, and they
always return `applied: false` and `live_sound_changed: false`. They need an operator session; MCP uses
`garage_operation`.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `phase.polarity_summation` | `pair` (`stereo`, `sub_main` or `biamp`) | `crossover_topology` (`LR2`, `LR4`, `BW2`, `BW4` or `none`), `crossover_hz` (20 to 20000), `delay_ms` (0 to 200, default 0), `polarity_a` and `polarity_b` (`normal`, the default, or `inverted`), `level_a_db` and `level_b_db` (-60 to 0, default 0), `tweeter_hpf_hz` (800 to 20000), `measured_phase_difference` | `{applied,live_sound_changed,schema_version,kind,ok,verdict,inputs,channels,reference_hz,sum_at_crossover_db,null_depth_db,summed_ripple_db,max_sum_db,min_sum_db,phase_difference_deg,polarity_inversion_present,out_of_phase_at_crossover,recommended,curve,warnings,recommendations}` |
| `phase.group_delay` | | `sections`, `measured` (at least one of the two), `freq_min_hz` and `freq_max_hz` (1 to 100000, default 20 and 20000), `points` (8 to 512, default 121) | `{applied,live_sound_changed,schema_version,kind,ok,verdict,inputs,group_delay,measured_dips,max_eq_gain_db,warnings,recommendations}` |
| `phase.audit_plan` | `plan` | | `{applied,live_sound_changed,ok,safe,violations,warnings}` |

The argument schemas are flat: `plan` is `{"type": "object"}`, and `measured_phase_difference`, `sections` and `measured`
are `{"type": "array", "items": {"type": "object"}}`. How many there are and what is inside is checked by the operation,
which refuses unknown fields, booleans as numbers and numbers that are not finite:

| Entry of | Fields |
|---|---|
| `measured_phase_difference` (1 to 512) | `freq_hz`, `phase_deg`: phase of b minus phase of a |
| `sections` (up to 32), `highpass` or `lowpass` | `type`, `topology` (`LR2`, `LR4`, `BW2` or `BW4`), `freq_hz` |
| `sections`, `sealed` | `type`, `fc_hz` (5 to 500), `qtc` (0.1 to 5) |
| `sections`, `ported` | `type`, `fb_hz` (5 to 500), and optionally `ql` (1 to 1000) |
| `sections`, `allpass` | `type`, `order` (1 or 2), `freq_hz`, and only for order 2 `q` (0.1 to 20) |
| `measured` (8 to 512) | `freq_hz`, `magnitude_db`, and the same one of `phase_deg` and `excess_phase_deg` in every entry |

- Channel a is the left speaker, the sub or the woofer, and gets the low-pass; b is the right speaker, the main or the
  tweeter, and gets the high-pass. `delay_ms` is how much later b arrives. Measured frequencies must ascend.
- `sub_main` and `biamp` need `crossover_topology`, and `crossover_hz` unless that is `none`. `tweeter_hpf_hz` is only for
  `biamp`; without it `crossover_hz` is the corner of the tweeter high-pass and must be 800 Hz or more.
- `null_depth_db` is how far the sum is below an in-phase sum at `reference_hz`. `verdict` is `aligned`, `partial_loss`
  (more than 1 dB) or `cancellation` (more than 6 dB).
- `recommended` has the best delay and polarity: `change_needed`, `delay_channel` and `flip_channel` (`a`, `b` or null),
  `delay_adjust_ms` (0 to 20), `polarity_a`, `polarity_b`, the expected sums, and `max_eq_gain_db`, which is always 0.
- `group_delay` is null without `sections`, and `measured_dips` is null without `measured`. The threshold is one cycle in
  the bass and 1.6 ms from 625 Hz up. `verdict` is `below_threshold`, `bass_overhang`, `transient_smear`,
  `bass_overhang_and_transient_smear` or `not_evaluated`. A dip is `minimum_phase`, `non_minimum_phase` or
  `inconclusive`; none of them justifies a boost.
- Both reports have `ok: true` whatever the `verdict`. Input that cannot be evaluated is refused, not returned.
- `phase.audit_plan` takes a complete report, an object with `inputs` and any report fields as claims, or an object with
  `summation`, `group_delay` or both, and optionally `eq` (`{freq_hz,gain_db,q}`, cuts only). It calculates everything
  again. A wrong claim, a boost, a negative delay, a biamp without a tweeter high-pass or a cancellation of more than 6 dB
  is a violation with `ok: false`, not an error. A cancellation is judged with the `recommended` change if the plan
  states one.

Errors: `invalid_arguments` (schema, which includes the numbers and choices that are arguments), `invalid_request` (input
that the calculation refuses, such as a missing crossover frequency or a bad section; never for what is in `plan`),
`safety_violation` (a result that is marked as applied or suggests a boost or a delay out of range; none is returned).

### Profile diff operations

Three agent harness operations show what differs between two audio profiles and whether a protection is lost, make a
checklist for the change, and check such a result. They compute only: nothing is stored, applied or played, and they
always return `applied: false` and `live_sound_changed: false`. They need an operator session; MCP uses
`garage_operation`. The profiles are taken as stated; no stored or active profile is read.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `profile_diff.diff` | `before`, `after` | `max_safe_ceiling_dbfs` (-120 to 0), `notes` (up to 500 characters) | `{applied,live_sound_changed,schema_version,kind,ok,status,migration_verdict,requires_rollback_snapshot,changed_fields,deltas,blocking_regressions,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `profile_diff.migration_plan` | `before`, `after` | `max_safe_ceiling_dbfs`, `notes` | `{applied,live_sound_changed,schema_version,kind,ok,status,verdict,blocked,migration_verdict,requires_rollback_snapshot,changed_fields,blocking_regressions,steps,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `profile_diff.audit` | `inputs`, `result` | | `{applied,live_sound_changed,schema_version,kind,ok,status,audited_kind,recomputed_status,recomputed_migration_verdict,checks,recommendations,warnings,violations,safety_note}` |

The argument schemas are flat: `before`, `after`, `inputs` and `result` are `{"type": "object"}`. What is inside is
checked by the operation, which refuses unknown fields, booleans as numbers and numbers that are not finite. Every field
of a profile is optional, null means not stated, and `after` must state at least one:

| Field of a profile | Value |
|---|---|
| `name`, `driver_notes`, `room_notes` | text of up to 64, 500 and 500 characters; never changes a check |
| `topology` | `2.0`, `2.1` or `biamp` |
| `limiter_ceiling_dbfs`, `measurement_ceiling_dbfs` | dBFS |
| `tweeter_highpass_hz`, `tweeter_highpass_slope_db_per_oct`, `subsonic_highpass_hz` | Hz and dB per octave; 0 or less is off |
| `sub_ported`, `port_tuning_hz` | true or false; 5 to 200 Hz |
| `peq_bands` | up to 32 of `{freq_hz,gain_db,q}` |
| `delays_ms` | milliseconds by channel name, up to 16 channels |
| `playback_cap_minutes` | minutes |
| `target_curve_tilt_db_per_oct` | -24 to 24 |

- A dangerous but well-formed value is reported, not refused. These fail: a tweeter high-pass that is missing where one
  is needed, below 800 Hz or more than 1/3 octave lower; its slope off or lowered to less than 12 dB per octave; a ported
  sub without a subsonic high-pass of at least 0.65 times the port tuning; an EQ band above 0 dB; a limiter ceiling above
  0 dBFS or `max_safe_ceiling_dbfs`, or no longer stated; a playback cap that is not above 0 and up to 240 minutes; a
  measurement ceiling above -12 dBFS; a negative delay.
- `status` is `pass`, `warn` or `fail`, and `ok` is false only for `fail`. `migration_verdict` is `safe_upgrade`,
  `review_changes` or `safety_regression_blocked` accordingly. `blocking_regressions` has `{check,message,fix}`.
- `deltas` has `{before,after,delta,change}` for each field, and for each channel of `delays_ms`; `change` is `added`,
  `removed`, `modified` or `unchanged`. `deltas.peq_bands` pairs the bands and compares both EQ curves.
- `steps` of a plan are `{step,id,action,required,why,changes}`: `snapshot`, `mute`, `apply`, `validate`, `measure`,
  `listen` and `keep_rollback`. They are for a person; no operation carries them out. If a check fails, `verdict` is
  `fail`, `blocked` is true and `steps` is empty; otherwise `verdict` is `pass` or `review`.
- `profile_diff.audit` takes the arguments of one of the other two as `inputs` and what it returned as `result`, and works
  it out again. Any difference fails, and so does text that tells to weaken a protection or to play louder.
- **`ok` of `profile_diff.audit` says that the result is genuine, not that the migration is safe.** An honest result that
  blocks the migration has `ok: true` with warnings; read `recomputed_status` and `recomputed_migration_verdict`, which
  are null if they could not be worked out.

Errors: `invalid_arguments` (schema), `invalid_request` (a refused value inside a profile; never for what is in `inputs`
or `result`), `safety_violation` (a result that is marked as applied, or a plan with an EQ boost; none is returned).

### Power and grounding operations

Three agent harness operations add up what shares one branch circuit, rank the causes of hum with safe remedies, and
check such a report. They compute only: nothing is stored, switched, applied or played, and they always return
`applied: false` and `live_sound_changed: false`. They need an operator session; MCP uses `garage_operation`.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `power.circuit_budget` | `loads` | `circuit` (`us_15a_120v`, the default, `us_20a_120v`, `eu_16a_230v` or `uk_13a_230v`), `voltage_v` (100 to 250), `breaker_amps` (5 to 20), `length_m` (0.5 to 150, default 15), `wire_awg` (14 or 12), `gfci` (default true) | `{applied,live_sound_changed,schema_version,ok,safe,verdict,kind,inputs,circuit,loads,totals,starting,voltage_drop,gfci_risks,power_on_sequence,power_off_sequence,critical_violations,checks,violations,warnings,recommendations,safety_note}` |
| `power.ground_loop` | `interconnect` (`balanced_xlr_trs`, `unbalanced_rca_ts`, `mixed` or `optical_spdif`) | `symptom` (`mains_fundamental`, `second_harmonic`, `usb_whine_digital`, `rf_buzz`, `dimmer_buzz` or `turn_on_thump`), `observed_hz` (20 to 20000), `mains_hz` (50 or 60, the default), `ac_circuits` (1 to 16, default 1), `usb_connection` (`usb_direct`, `usb_isolated` or `none`, the default), `cable_tv_or_antenna_connected` (default false), `parallel_power_cable_run_m` (0 to 200, default 0), `proposed_fixes` | `{applied,live_sound_changed,schema_version,ok,safe,verdict,kind,inputs,assessment,causes,remediation,screened_fixes,safe_alternatives,critical_violations,checks,violations,warnings,recommendations,safety_note}` |
| `power.audit_plan` | `plan` | | `{applied,live_sound_changed,schema_version,ok,safe,verdict,recalculated,checks,violations,warnings,recommendations,safety_note}` |

The argument schemas are flat: `plan` is `{"type": "object"}`, `loads` is `{"type": "array", "items": {"type": "object"}}`,
and an item of `proposed_fixes` is a string or an object. How many there are and what is inside is checked by the
operation, which refuses unknown fields, booleans as numbers and numbers that are not finite:

| Entry of | Fields |
|---|---|
| `loads` (1 to 32), with a preset | `preset`, and optionally any field of the next row except another `category` |
| `loads`, without one | `name` (up to 64 characters), `category`, `continuous_watts` (0.1 to 10000), and optionally `quantity` (1 to 20), `peak_watts`, `inrush_multiplier` (1 to 30), `power_factor` (0.3 to 1), `continuous_duty`, `gfci_sensitive` |
| `proposed_fixes` (up to 16) | text of up to 500 characters, or `action` and optionally `target` and `description` |

- A `category` is `lighting`, `appliance`, `workshop_heater`, `workshop_motor`, `audio_source`, `dac_dsp`, `power_amp` or
  `subwoofer`. The presets are in `docs/power-grounding-advisor.md`. The values of a load are for one unit.
- Give either `circuit`, or both `voltage_v` and `breaker_amps`. `length_m` is one way. `wire_awg` is 14 up to 15 A and 12
  above, unless stated. `power.ground_loop` needs `symptom`, or an `observed_hz` at once or twice `mains_hz`.
- `ok` is always true, because the calculation worked. **`safe` is the answer**: it is false exactly if `verdict` is `fail`
  and not `pass` or `warn`. An overloaded circuit or a dangerous fix is such a result, not an error.
- A proposed fix that would lift the safety earth, bypass ground-fault protection or fit a larger breaker is `rejected` in
  `screened_fixes` and listed in `critical_violations`. `not_flagged` means only that no such thing was recognized.
- `power.audit_plan` takes a whole result of one of the other two and calculates it again from its `inputs`. Whatever is
  missing, malformed, different, marked as applied or dangerous is a violation with `safe: false`, not an error.
  `recalculated` has the main figures, or is null if the inputs cannot be evaluated.

Errors: `invalid_arguments` (schema, which includes the numbers and choices that are arguments), `invalid_request` (a
refused value inside a load or fix, or arguments that do not go together; never for what is in `plan`),
`safety_violation` (a result that is marked as applied, or whose recommendations name a way around the safety earth,
ground-fault protection or a breaker, which a load with such a name can cause; none is returned).

The commands `garage-audio power budget`, `ground-loop` and `audit` do the same with one JSON file, or `-` for the standard
input: an object with these arguments, and for `audit` the plan itself or an object with only `plan`. Exit status: 0 if
`safe`, 1 if not or if the input cannot be read, 2 on a usage error or a refused value.

### Noise floor operations

Three agent harness operations rate the background noise and what it masks, add up the noise dose of a day, and check such
a report. They compute only: nothing is stored, applied or played, and they always return `applied: false` and
`live_sound_changed: false`. They need an operator session; MCP uses `garage_operation`. Nothing is measured; the levels
are taken as stated, at the ear of the listener.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `noise_floor.evaluate` | | exactly one of `preset`, `octave_bands_db` and `ambient_dba` (0 to 140); `ambient_dbc` (0 to 140), `target_listening_dba` (30 to 110, default 75), `session_minutes` (0.001 to 240, default 60), `safe_ceiling_dba` (30 to 85, default 85) | `{applied,live_sound_changed,schema_version,kind,ok,status,ambient_source,preset,ambient_is_estimate,octave_bands_db,nc,ambient_dba,ambient_dbc,c_minus_a_db,dynamic_range_window_db,broadband_margin_db,masking_margins,target_listening_dba,safe_ceiling_dba,combined_leq_dba,niosh_allowed_minutes,session_minutes,dose_pct,remaining_safe_minutes,remaining_playback_minutes,max_leq_for_session_dba,recommended_trim_db,pause_music_recommended,hearing_protection_recommended,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `noise_floor.session_exposure` | `segments` | `target_spl_dba` (30 to 110, default 75), `hearing_protection_nrr` (0 to 40) | `{applied,live_sound_changed,schema_version,kind,ok,status,segments,total_minutes,music_minutes,average_level_dba,dose_pct,twa_dba,protected_dose_pct,protected_twa_dba,target_spl_dba,target_allowed_minutes,remaining_safe_minutes,remaining_limited_by,remaining_limits_minutes,recommended_trim_db,pause_music_recommended,hearing_protection_recommended,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `noise_floor.audit_plan` | `plan` | | `{applied,live_sound_changed,schema_version,kind,ok,status,audited_kind,recomputed_status,checks,recommendations,warnings,violations,safety_note}` |

The argument schemas are flat: `plan` is `{"type": "object"}`, `segments` is `{"type": "array", "items": {"type": "object"}}`,
and `octave_bands_db` is an object or an array of numbers (0 to 140). What is inside is checked by the operation, which
refuses unknown fields, booleans as numbers and numbers that are not finite.

- `preset` is `idle_garage`, `mini_split_hvac`, `box_fan`, `open_bay_street`, `dust_collector`, `air_compressor` or
  `table_saw`: typical estimates, not measurements. `ambient_dbc` does not go with it.
- `octave_bands_db` has all eight unweighted levels, by the names `63`, `125`, `250`, `500`, `1000`, `2000`, `4000` and `8000`
  or as a list in this order.
- `segments` has 1 to 32 entries with `minutes`, exactly one of `level_dba`, `preset` and `octave_bands_db` for the noise,
  and optionally `label` (up to 64 characters), `music_dba` and `hearing_protection_nrr`. Together they are at most 960
  minutes, of which 240 with music.
- `status` is `pass`, `warn` or `fail`, and `ok` is false only for `fail`: noise of 80 dBA or more at the ear, or more than
  100 % of the daily noise dose of NIOSH. That is a result, not an error.
- `recommended_trim_db` is 0 or a cut, never a boost; -60 stands for `pause_music_recommended`. Noise is never a reason to
  play louder.
- `noise_floor.audit_plan` takes a whole result of one of the other two and works it out again from its `inputs`. Whatever
  is missing, malformed, different, marked as applied or a boost is a violation with `ok: false`, not an error.
- **`ok` of `noise_floor.audit_plan` says that the result is genuine, not that the noise is safe.** An honest result with the
  status `fail` has `ok: true` with warnings; read `recomputed_status`, which is null if it could not be worked out.

Errors: `invalid_arguments` (schema, which includes the ranges of the numbers that are arguments), `invalid_request` (no or
more than one source of the noise, or a refused value inside an object; never for what is in `plan`), `safety_violation` (a
result that is marked as applied or has a trim above 0; none is returned).

The commands `garage-audio noise-floor floor`, `exposure` and `audit` do the same with one JSON file, or `-` for the
standard input: an object with these arguments, and for `audit` the plan itself. Exit status: 0 if `ok`, 1 if not or if
the input cannot be read, 2 on a usage error or a refused value.

### Enclosure operations

Three agent harness operations work out a sealed or ported speaker cabinet, rank several of them, and check a proposed one.
They compute only: nothing is stored, applied or played, and they always return `applied: false` and
`live_sound_changed: false`. They need an operator session; MCP uses `garage_operation`.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `enclosure.design` | | `preset`, `driver` (at least one of the two), `alignment` (`sealed` or `ported`), `vb_liters` (0.5 to 3000), `fb_hz` (10 to 200), `port`, `input_power_watts` (0.1 to 10000), `subsonic_hpf_hz` (5 to 200), `subsonic_hpf_type` (`butterworth_24`, the default, or `linkwitz_riley_24`), `target_qtc` (0.5 to 1.2) | `{applied,live_sound_changed,schema_version,ok,safe,verdict,inputs,defaults_used,alignment,alignment_label,vb_liters,fb_hz,alpha,fc_hz,qtc,f3_hz,response_peak_db,port,port_velocity_mps,subsonic_hpf_hz,subsonic_filter,excursion,power,max_safe_power_watts,max_spl_db,driver,cabinet,frequency_response,checks,violations,warnings,recommendations,safety_note}` |
| `enclosure.compare` | `candidates` | `goal` (`deepest_bass`, `compact`, `max_spl` or `balanced`, the default) | `{applied,live_sound_changed,schema_version,ok,safe,goal,best,ranking,candidates,recommendations,safety_note}` |
| `enclosure.audit_plan` | `plan` | | `{applied,live_sound_changed,schema_version,ok,safe,verdict,recalculated,checks,violations,warnings,recommendations,safety_note}` |

The argument schemas are flat: `driver`, `port` and `plan` are `{"type": "object"}`, and `candidates` is
`{"type": "array", "items": {"type": "object"}}`. What is inside is checked by the operation, which refuses unknown fields,
booleans as numbers and numbers that are not finite:

| Object | Fields |
|---|---|
| `driver` | `fs_hz`, `qts`, `vas_liters`, `sd_cm2`, `xmax_mm`, `pe_watts`, `re_ohm`, `sensitivity_db_1w1m`, all needed without a preset, and optionally `name`, `qes`, `qms`, `le_mh` |
| `port` | `port_diameter_mm`, or `port_width_mm` and `port_height_mm`; optionally `port_length_mm`, `port_count` (1 to 8), `flared` |
| entry of `candidates` (2 to 6) | the arguments of `enclosure.design`, and optionally a unique `name` |

- `preset` is `mini_workshop_5in`, `compact_bookshelf_6in`, `garage_two_way_8in`, `pa_midbass_10in`, `sealed_sub_12in` or
  `ported_sub_15in`. Values of `driver` replace those of the preset.
- `fb_hz` and `port` are only for a ported cabinet. `target_qtc` is only for a sealed one, and not together with `vb_liters`.
  `defaults_used` names what was filled in.
- A ported design always has a subsonic high-pass filter, by default at 0.8 times the tuning.
- `ok` is always true, because the calculation worked. **`safe` is the answer**: for a design and an audit it is false exactly
  if `verdict` is `fail` and not `pass` or `warn`. An unsafe cabinet is such a result, not an error.
- `enclosure.compare` ranks unsafe candidates last. `best` is null and `safe` false only if no candidate is safe; each
  candidate has its own `safe`.
- `enclosure.audit_plan` takes the arguments of `enclosure.design` or its whole result and works everything out again. It
  fills nothing in: a plan without its volume or power, or a ported one without its tuning, port or subsonic filter, fails.
  Whatever is missing, malformed, different or marked as applied is a violation with `safe: false`, not an error.
  `recalculated` has the main figures, or is null if the plan cannot be evaluated.

Errors: `invalid_arguments` (schema, which includes the numbers and choices that are arguments), `invalid_request` (a
refused value inside an object, arguments that do not go together or a cabinet that cannot be worked out; never for what
is in `plan`), `safety_violation` (a result that is marked as applied, or a ported cabinet without a subsonic filter; none
is returned).

The commands `garage-audio enclosure design`, `compare` and `audit` do the same with one JSON file, or `-` for the standard
input: an object with these arguments, and for `audit` the plan itself or an object with only `plan`. Exit status: 0 if
`safe`, 1 if not or if the input cannot be read, 2 on a usage error or a refused value.

### BOM operations

Three agent harness operations say whether a DAC, amplifiers, speakers and cables fit together, compare a bill of materials
with a budget, and check such a report. They compute only: nothing is stored, bought, applied or played, and they always
return `applied: false` and `live_sound_changed: false`. They need an operator session; MCP uses `garage_operation`. The
ratings and prices are taken as stated.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `bom.validate_signal_chain` | `topology` (`2.0`, `2.1`, `biamp` or `biamp_sub`), `dac`, `amps`, `speakers` | `cables`, `bringup_accessories`, `distance_m` (0.5 to 30, default 3), `f_protect_hz` (100 to 20000, default 1000) | `{applied,live_sound_changed,schema_version,kind,ok,status,compatible,topology,required_channels,dac_channels,amp_channels,amps,speakers,interconnect_balanced,speaker_cable,tweeter_protection,spl,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `bom.evaluate_budget` | `items`, `budget_usd` (1 to 10000000), `topology` | `measurement_mic`, `tweeter_protection_cap` | `{applied,live_sound_changed,schema_version,kind,ok,status,verdict,topology,budget_usd,total_cost_usd,required_cost_usd,optional_cost_usd,within_budget,budget_delta_usd,budget_delta_pct,items,categories,missing_categories,measurement_planned,tweeter_protection_planned,largest_category,bottlenecks,drop_candidates,cost_after_drops_usd,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `bom.audit_plan` | `plan` | | `{applied,live_sound_changed,schema_version,kind,ok,status,audited_kind,recomputed_status,checks,recommendations,warnings,violations,safety_note}` |

The argument schemas are flat: `dac`, `cables`, `bringup_accessories` and `plan` are `{"type": "object"}`, and `amps`,
`speakers` and `items` are `{"type": "array", "items": {"type": "object"}}`. What is inside is checked by the operation,
which refuses unknown fields, booleans as numbers and numbers that are not finite:

| Object | Fields |
|---|---|
| `dac` | `channels`, `output_type` (`balanced` or `unbalanced`), `max_output_vrms`, `sample_rate_hz` |
| entry of `amps` (1 to 16) | `name`, `channels`, `rated_watts_8ohm`, `rated_watts_4ohm`, `min_load_ohm`, `input_sensitivity_vrms`, `input_type` |
| entry of `speakers` (1 to 32) | `name`, `role` (`main`, `sub`, `woofer` or `tweeter`), `nominal_ohm`, `rms_watts`, `sensitivity_db_1w1m` |
| `cables`, all optional | `interconnect_length_m`, `interconnect_type`, `speaker_run_m`, `speaker_awg` |
| `bringup_accessories`, all optional | `tweeter_protection_cap_uf`, `measurement_mic`, `gfci_circuit` |
| entry of `items` (1 to 100) | `category`, `name`, `qty`, `unit_price_usd`, and optionally `required` (default true) |
| `plan` | `kind` (`signal_chain` or `bom_budget`), `inputs`, `result` |

- Every speaker is an entry of its own on an amplifier channel of its own. List the amplifiers in the order of the roles.
- A `category` is `host_dac`, `amplification`, `speakers`, `cables_wiring`, `measurement_calibration` or
  `acoustic_treatment`. A price of 0 stands for something that is already there.
- `status` is `pass`, `warn` or `fail`, and `ok` is false only for `fail`. Gear that does not fit together, for which
  `compatible` is false too, or a budget that fails is such a result, not an error.
- A biamp chain without a stated tweeter protection capacitor is a warning: install one before the first power-up.
- `verdict` is `within_budget`, `over_budget_optional` (a warning: `drop_candidates` would cure it), `over_budget` or
  `incomplete`. `budget_delta_usd` is the cost minus the budget, so it is positive when over the budget.
- `bom.audit_plan` takes the arguments of one of the other two as `inputs` and its whole result as `result`, and works it
  out again. Whatever is missing, malformed, different or marked as applied is a violation with `ok: false`, not an error.
- **`ok` of `bom.audit_plan` says that the result is genuine, not that the plan is good.** An honest result with the status
  `fail` has `ok: true` with warnings; read `recomputed_status`, which is null if it could not be worked out.

Errors: `invalid_arguments` (schema, which includes the numbers and choices that are arguments), `invalid_request` (a
refused value inside an object or list; never for what is in `plan`), `safety_violation` (a result that is not marked as
not applied; none is returned).

The commands `garage-audio bom chain`, `budget` and `audit` do the same with one JSON file, or `-` for the standard input:
an object with these arguments, and for `audit` the plan itself or an object with only `plan`. Exit status: 0 if `ok`, 1 if
not or if the input cannot be read, 2 on a usage error or a refused value.

### Listening test operations

Four agent harness operations match the levels of configurations, plan a blind listening test, judge its answers, and check
such a report. They compute only: nothing is stored, applied or played, and they always return `applied: false` and
`live_sound_changed: false`. They need an operator session; MCP uses `garage_operation`. Nothing is measured; levels and
answers are taken as stated.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `listening_test.level_match` | `configs` | `tolerance_db` (0 to 3, default 0.2), `max_cut_db` (1 to 60, default 24) | `{applied,live_sound_changed,schema_version,kind,ok,status,metric,target_level_db,spread_db,tolerance_db,max_cut_db,configs,inputs,warnings,violations}` |
| `listening_test.plan` | | `test_type` (`abx`, the default, `ab_preference` or `abc_hr`), `trials` (1 to 500, default 16), `alpha` (above 0, below 0.5, default 0.05), `target_power` (above 0, below 1, default 0.8), `expected_accuracy` (above chance, at most 1, default 0.85), `seed` (0 or more), `listening_spl_dba` (30 to 130, default 78), `clip_seconds` (1 to 600, default 30), `rest_seconds` (0 to 600, default 10), `configs` | `{applied,live_sound_changed,schema_version,kind,ok,status,test_type,inputs,statistics,seed,schedule,worksheet,session,level_match,recommendations,warnings,violations}` |
| `listening_test.evaluate` | `trials` (1 to 100000) | `test_type` (as above), `correct` (0 to 100000), `prefer_a` (0 to 100000), `prefer_b` (0 to 100000), `alpha` (as above) | `{applied,live_sound_changed,schema_version,kind,ok,status,test_type,inputs,chance_probability,tails,counted_trials,ties,p_value,alpha,proportion,wilson_ci_95,verdict,recommended_trials,recommendation,warnings,violations}` |
| `listening_test.audit` | `plan` | | `{applied,live_sound_changed,schema_version,kind,ok,status,checks,recommendations,warnings,violations}` |

The argument schemas are flat: `plan` is `{"type": "object"}` and `configs` is
`{"type": "array", "items": {"type": "object"}}`. What is inside is checked by the operation, which refuses unknown fields,
booleans as numbers and numbers that are not finite.

- `configs` has 2 to 6 entries with a unique `id`, a `label` and either `measured_spl_db` or `measured_lufs` (-120 to 140),
  the same one for all.
- The quietest configuration is the target. `trim_db` is 0 or a cut, never a boost.
- **`schedule`, `seed` and `inputs` of a plan reveal the answers: show the listener only `worksheet`.** Without a `seed` the
  schedule is always the same; give one that the listener does not know. A seed above 2^53 is refused, as is every such
  integer in an argument.
- A plan without `configs` is at best a `warn`, because nothing shows that the levels are equal.
- `abx` and `abc_hr` need `correct`, `ab_preference` needs `prefer_a` and `prefer_b`; what is missing there from `trials` is
  a tie. Chance is 1/2, and 1/3 for `abc_hr`.
- `verdict` is `statistically_significant`, `inconclusive` or `underpowered`. The last two are warnings, not failures.
- `status` is `pass`, `warn` or `fail`, and `ok` is false only for `fail`: levels more than `max_cut_db` apart or not matched
  to within `tolerance_db`; a listening level above 100 dBA; a matched SPL above 100 dB that is also more than 3 dB above the
  planned level; or a session above 240 minutes or the daily noise dose of NIOSH. That is a result, not an error.
- `listening_test.audit` takes a whole result of one of the other three and works it out again from its `inputs`. Whatever is
  missing, malformed, different, marked as applied or a boost is a violation with `ok: false`, not an error. Unlike for
  `bom.audit_plan`, an honest result with the status `fail` fails the audit too.

Errors: `invalid_arguments` (schema, which includes the ranges of the numbers that are arguments), `invalid_request` (a
refused value inside `configs`, an `expected_accuracy` not above chance, or answers that do not fit the test or are more than
its trials; never for what is in `plan`), `safety_violation` (a result that is not marked as not applied, or has a trim above
0; none is returned).

The commands `garage-audio listening-test level-match`, `plan`, `evaluate` and `audit` do the same with one JSON file, or `-`
for the standard input: an object with these arguments, and for `audit` the plan itself or an object with only `plan`. The
text output of `plan` leaves out the schedule and the seed; only `--json` has them. Exit status: 0 if `ok`, 1 if not or if
the input cannot be read, 2 on a usage error or a refused value.

### Maintenance operations

Three agent harness operations compare a checkup of today with the baseline, say which maintenance task is due, and check
such a report. They compute only: nothing is measured, stored, applied or played, and they always return `applied: false`
and `live_sound_changed: false`. They need an operator session; MCP uses `garage_operation`. The values are taken as
stated; the causes are likely ones, not a diagnosis.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `maintenance.evaluate_drift` | `baseline`, `current` | | `{applied,live_sound_changed,schema_version,kind,ok,status,severity,verdict,metrics,metrics_not_compared,likely_causes,inspection_checklist,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `maintenance.plan_schedule` | | at least one of `days_since_amp_dust_clean` (0 to 36500), `days_since_terminal_check` (0 to 36500), `days_since_gfci_test` (0 to 36500), `days_since_baseline_sweep` (0 to 36500), `days_since_config_backup` (0 to 36500), `environment_class` (`conditioned`, the default, `unconditioned_mild` or `unconditioned_dusty_humid`) | `{applied,live_sound_changed,schema_version,kind,ok,status,severity,verdict,due_now,due_soon,up_to_date,not_recorded,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `maintenance.audit_plan` | `plan` | | `{applied,live_sound_changed,schema_version,kind,ok,status,audited_kind,recomputed_severity,recomputed_verdict,checks,recommendations,warnings,violations,safety_note}` |

The argument schemas are flat: `baseline`, `current` and `plan` are `{"type": "object"}`. What is inside is checked by the
operation, which refuses unknown fields, booleans as numbers and numbers that are not finite:

| Object | Fields |
|---|---|
| `baseline` and `current`, all optional, but at least one metric in both | `spl_db` (0 to 160), `thd_pct` (0 to 100), `noise_floor_dbfs` (-200 to 0), `channel_balance_db` (-60 to 60, left minus right), `crossover_phase_shift_deg` (-360 to 360), `usb_xruns_per_hour` (0 to 1000000) |
| `plan` | `inputs`, `result` |

- `metrics` has `baseline`, `current`, `delta`, `severity` and `compared` for each metric. `delta` is `current` minus
  `baseline`. One that is not in both checkups is not judged and is listed in `metrics_not_compared`.
- `severity` is `ok`, `warn` or `action_required`, and `status` is `pass`, `warn` or `fail` to match. `ok` is false only for
  `fail`: a drift that needs action or a safety task that is due now is such a result, not an error.
- `verdict` of a drift is `healthy`, `monitor` or `inspect_now`. `inspection_checklist` is in the order of the work, with the
  power off first.
- `verdict` of a schedule is `up_to_date`, `maintenance_due_soon`, `maintenance_due` or `safety_task_due`. The tasks are
  `gfci_test` and `config_backup`, which are the safety tasks, `terminal_check`, `amp_dust_clean` and `baseline_sweep`.
- A task without a record is due now and listed in `not_recorded`, so a schedule without `days_since_gfci_test` or
  `days_since_config_backup` always has `ok: false`.
- `maintenance.audit_plan` takes the arguments of one of the other two as `inputs` and its whole result as `result`, and
  works it out again. Whatever is missing, malformed, different or marked as applied is a violation with `ok: false`, not an
  error.
- **`ok` of `maintenance.audit_plan` says that the result is genuine, not that the system is healthy.** An honest result with
  the status `fail` has `ok: true` with warnings; read `recomputed_severity` and `recomputed_verdict`, which are null if they
  could not be worked out.

Errors: `invalid_arguments` (schema, which includes the days, the environment and a schedule without any argument),
`invalid_request` (a refused value inside `baseline` or `current`, or no metric that is in both; never for what is in
`plan`), `safety_violation` (a result that is not marked as not applied; none is returned).

The commands `garage-audio maintenance drift`, `schedule` and `audit` do the same with one JSON file, `--input` with a file, or
`-` for the standard input: an object with these arguments, and for `audit` the plan itself (`inputs` and `result`) or an
object with only `plan`. `--json` prints the result as it is here, or `ok: false` with an `error`. Exit status: 0 if `ok`, 1 if
not or if the input cannot be read, 2 on a usage error or a refused value.

### Rack thermal operations

Three agent harness operations add up the heat of the devices in a rack, say how much air its cabinet needs and how warm it
gets, and check such a report. They compute only: nothing is measured, stored, applied or played, no fan is switched, and they
always return `applied: false` and `live_sound_changed: false`. They need an operator session; MCP uses `garage_operation`.
The figures are for planning and do not replace a thermometer in the rack.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `rack_thermal.evaluate_heat_load` | `devices` | `ambient_c` (-20 to 60, default 25) or `ambient_f` (-4 to 140), `cabinet_width_mm` (10 to 10000), `cabinet_height_mm` (10 to 10000), `cabinet_depth_mm` (10 to 10000), `cabinet_volume_l` (0.1 to 1000000), `cabinet_surface_m2` (0.001 to 1000), `cabinet_material` (`steel_sheet`, the default, `wood` or `plastic`) | `{applied,live_sound_changed,schema_version,kind,ok,status,severity,verdict,flags,total_heat_w,devices,heat_by_kind_w,ambient_c,ambient_f,cabinet_volume_l,cabinet_surface_m2,heat_density_w_per_l,passive_capacity_w,passive_sufficient,cooling_needed,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `rack_thermal.plan_ventilation` | | `devices` or `total_heat_w` (0 to 1000000), exactly one of the two; `ambient_c` (-20 to 60, default 25) or `ambient_f` (-4 to 140), `cabinet_width_mm` (10 to 10000), `cabinet_height_mm` (10 to 10000), `cabinet_depth_mm` (10 to 10000), `cabinet_volume_l` (0.1 to 1000000), `cabinet_surface_m2` (0.001 to 1000), `cabinet_material` (as above), `target_max_internal_c` (25 to 50, default 45), `dust_filter_class` (`none`, the default, `coarse_mesh`, `merv8`, `merv11` or `hepa`), `intake_exhaust_layout` (`sealed`, `passive_vents`, the default, `active_exhaust` or `push_pull`), `vent_area_cm2` (0.1 to 100000), `fan_cfm` (0.1 to 100000), `fan_count` (1 to 64, default 1), `fan_dba_at_1m` (0 to 120) | `{applied,live_sound_changed,schema_version,kind,ok,status,severity,verdict,flags,total_heat_w,ambient_c,ambient_f,cabinet_volume_l,cabinet_surface_m2,target_max_internal_c,delta_t_c,required_cfm,required_m3_per_hr,required_free_air_cfm,filter_derating,effective_cfm,surface_capacity_w,internal_c,thermal_headroom_c,fan_noise_dba,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `rack_thermal.audit_plan` | `plan` | | `{applied,live_sound_changed,schema_version,kind,ok,status,audited_kind,recomputed_severity,recomputed_verdict,checks,recommendations,warnings,violations,safety_note}` |

The argument schemas are flat: `plan` is `{"type": "object"}` and `devices` is
`{"type": "array", "items": {"type": "object"}}`. What is inside is checked by the operation, which refuses unknown fields,
booleans as numbers and numbers that are not finite:

| Object | Fields |
|---|---|
| entry of `devices` (1 to 64) | `kind`, and optionally `name`, `count` (1 to 32, default 1), `duty_cycle` (0 to 1), `idle_w` and `heat_w`, the measured heat of one device, which replaces the model |
| of the kind `amp_class_ab`, `amp_class_d` or `sub_plate_amp` | also `rated_output_w`, all channels together, needed without `heat_w`; optionally `efficiency` (0.01 to 0.99), and only for `sub_plate_amp` `sub_class` (`class_ab` or `class_d`, the default) |
| of the kind `dsp_dac`, `sbc_host`, `power_supply` or `custom` | also `load_w`, needed without `idle_w` and `heat_w`; optionally, only for `power_supply`, `efficiency` |
| `plan` | `inputs`, `result` |

- Give the size of the cabinet as all three dimensions or as `cabinet_volume_l`. `cabinet_surface_m2` replaces the surface
  that follows from it.
- `fan_cfm` is the rating of one fan in free air. With `push_pull`, `fan_count` is the number of fans of one side.
  `vent_area_cm2` is intake and exhaust together, and counts only for `passive_vents`.
- `severity` is `ok`, `warn` or `action_required`, `verdict` is `suitable`, `improve` or `do_not_use_as_is`, and `status` is
  `pass`, `warn` or `fail` to match. `ok` is false only for `fail`: a rack that gets too hot is such a result, not an error.
- `flags` of a heat load may have `ambient_too_hot`, `passive_insufficient` and, as a warning, `high_heat_density`.
  `cooling_needed` is `passive`, `active` or, without a cabinet, `unknown`, which is a warning.
- `flags` of a ventilation may have `ambient_exceeds_target`, `insufficient_airflow`, `sealed_enclosure_overheat` and
  `thermal_shutdown_risk`, which make `ok` false, and `filter_choke_risk` and `fan_noise_high`, which are warnings.
- An airflow or a temperature that is not known is null and a warning, but a sealed cabinet of unknown size fails.
- `rack_thermal.audit_plan` takes the arguments of one of the other two as `inputs` and its whole result as `result`, and
  works it out again. Whatever is missing, malformed, different or marked as applied is a violation with `ok: false`, not an
  error.
- **`ok` of `rack_thermal.audit_plan` says that the result is genuine, not that the rack stays cool.** An honest result with
  the status `fail` has `ok: true` with warnings; read `recomputed_severity` and `recomputed_verdict`, which are null if they
  could not be worked out.

Errors: `invalid_arguments` (schema, which includes the numbers and choices that are arguments, and a ventilation without
`devices` and `total_heat_w`), `invalid_request` (a refused value inside `devices`, both `devices` and `total_heat_w`, both
`ambient_c` and `ambient_f`, or a cabinet with only some of its dimensions or with dimensions and a volume; never for what is
in `plan`), `safety_violation` (a result that is not marked as not applied; none is returned).

The commands `garage-audio rack-thermal heat-load`, `ventilation` and `audit` do the same with one JSON file, `--input` with a
file, or `-` for the standard input: an object with these arguments, and for `audit` the plan itself (`inputs` and `result`)
or an object with only `plan`. `--json` prints the result as it is here, or `ok: false` with an `error`. Exit status: 0 if
`ok`, 1 if not or if the input cannot be read, 2 on a usage error or a refused value.

### Environment operations

Four agent harness operations say how temperature and humidity move the sound, whether the equipment may be switched on in a
climate, what changes between two seasons, and check such a report. They compute only: nothing is measured, stored, applied or
played, and they always return `applied: false` and `live_sound_changed: false`. They need an operator session; MCP uses
`garage_operation`. The climate is taken as stated, and the data sheet of the equipment comes first where it is stricter.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `environment.compute_air_acoustics` | `ambient_temp_c` (-60 to 80), `relative_humidity_pct` (0 to 100) | `baseline_temp_c` (-60 to 80, default 20), `baseline_humidity_pct` (0 to 100, default 50), `pressure_kpa` (30 to 110, default 101.325), `distance_m` (0 to 1000, default 3), `room_modes_hz` (1 to 32 frequencies from 1 to 20000), `port_tuning_hz` (1 to 20000) | `{applied,live_sound_changed,schema_version,kind,ok,status,current,baseline,speed_of_sound_shift_pct,room_mode_shift_pct,port_tuning_shift_pct,room_modes,port_tuning,absorption,within_iso_9613_range,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `environment.evaluate` | `ambient_temp_c` (-60 to 80), `relative_humidity_pct` (0 to 100, but not 0) | `baseline_temp_c` (-60 to 80, default 20), `baseline_humidity_pct` (0 to 100, default 50), `pressure_kpa` (30 to 110, default 101.325), `distance_m` (0 to 1000, default 3), `equipment_surface_temp_c` (-60 to 80), `amp_max_ambient_c` (25 to 80, default 40), `amp_min_operating_c` (-60 to 60, default -10), `amp_topology` (`class_ab`, `class_d`, `class_a` or `class_h`), `enclosure_type` (`sealed`, `ported`, `passive_radiator` or `open_baffle`), `surround_material` (`rubber`, `butyl`, `santoprene`, `cloth` or `foam`), `dust_class` (`clean`, the default, `woodshop`, `metalshop` or `auto_bay`), `equipment_ip_rating`, `has_fan_or_filter`, `ventilation_clearance_cm` (0 to 1000), `duty_hours` (0 to 24) | `{applied,live_sound_changed,schema_version,kind,ok,status,power_on_allowed,recommended_trim_db,dew_point_c,frost_point_c,dew_point_margin_c,cold_trim_db,warm_up_minutes,thermal_derating_factor,thermal_trim_db,electronics_sealed,inspection_interval_days,air_acoustics,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `environment.compare_seasons` | | `winter` and `summer`, or `baseline` and `current`, exactly one of the two pairs; for both seasons `baseline_temp_c` (-60 to 80), `baseline_humidity_pct` (0 to 100), `pressure_kpa` (30 to 110), `distance_m` (0 to 1000), `amp_max_ambient_c` (25 to 80), `amp_min_operating_c` (-60 to 60), `amp_topology`, `enclosure_type`, `surround_material`, `dust_class`, `equipment_ip_rating`, `has_fan_or_filter`, `ventilation_clearance_cm` (0 to 1000), `duty_hours` (0 to 24), all as above; `room_modes_hz` and `port_tuning_hz` (1 to 20000) in the first season | `{applied,live_sound_changed,schema_version,kind,ok,status,compared,seasons,speed_of_sound_shift_pct,room_mode_shift_pct,port_tuning_shift_pct,room_modes,port_tuning,absorption,seasonal_profile,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `environment.audit_plan` | `plan` | | `{applied,live_sound_changed,schema_version,kind,ok,status,audited_kind,recomputed_status,power_on_allowed,checks,recommendations,warnings,violations,safety_note}` |

The argument schemas are flat: `winter`, `summer`, `baseline`, `current` and `plan` are `{"type": "object"}`, and
`room_modes_hz` is a list of numbers. A season has the arguments of `environment.evaluate`, and what it has itself wins over
what stands beside it. What is inside is checked by the operation, which refuses unknown fields, booleans as numbers and
numbers that are not finite.

- `equipment_ip_rating` is a text like `IP54` or `IP5X`, or a number like 54. What is not stated never counts as safe: an
  unknown rating is an unsealed device.
- **`power_on_allowed` is false if any check fails: keep the equipment off then.** `environment.compare_seasons` states it for
  each entry of `seasons`, and `environment.compute_air_acoustics` does not judge it.
- `recommended_trim_db` is the deeper of `cold_trim_db` and `thermal_trim_db`. Each is 0 or a cut, never a boost.
- `status` is `pass`, `warn` or `fail`, and `ok` is false only for `fail`: condensation, cold, heat or dust in which the
  equipment must stay off is such a result, not an error. For two seasons it is that of the worse one.
- Deltas are the current state minus the baseline, or the second season minus the first. Both seasons need the same
  `distance_m`.
- `environment.audit_plan` takes the whole result of one of the other three, **not** an object with `inputs` and `result`,
  and works it out again from the `inputs` in it. Whatever is missing, malformed, different, marked as applied or a boost is a
  violation with `ok: false`, not an error.
- **`ok` of `environment.audit_plan` says that the result is genuine, not that the climate is safe.** An honest result with
  the status `fail` has `ok: true` with warnings; read `recomputed_status`, which is null if it could not be worked out.
  `power_on_allowed` is true only for a genuine result of `environment.evaluate` without a failed check.

Errors: `invalid_arguments` (schema, which includes the numbers and choices that are arguments, and a comparison without a
whole pair of seasons), `invalid_request` (a refused value inside a season, a humidity that is 0 or impossible, a refused
rating, no or more than 32 room modes, an `amp_max_ambient_c` not above `amp_min_operating_c`, seasons of both pairs or with
different distances; never for what is in `plan`), `safety_violation` (a result that is not marked as not applied, or has a
trim above 0; none is returned).

The commands `garage-audio environment air`, `evaluate`, `seasons` and `audit` do the same with one JSON file, `--input` with a
file, or `-` for the standard input: an object with these arguments, and for `audit` the whole result itself or an object with
only `plan`. `--json` prints the result as it is here, or `ok: false` with an `error`. Exit status: 0 if `ok`, 1 if not or if
the input cannot be read, 2 on a usage error or a refused value.

### Cabling operations

Three agent harness operations say what a run of speaker cable costs in level, damping and heat, what a signal cable costs in
treble and how likely it picks up hum, and check such a report. They compute only: nothing is measured, stored, applied or
played, and they always return `applied: false` and `live_sound_changed: false`. They need an operator session; MCP uses
`garage_operation`. The values are taken as stated; the figures are for planning and replace neither the data sheets nor an
electrician.

| Operation | Required | Optional | Result |
|---|---|---|---|
| `cabling.evaluate_speaker_run` | `awg` (10 to 22, a whole number), `nominal_impedance_ohm` (2 to 16) | exactly one of `length_m` (0.01 to 1000, one way) and `length_ft` (0.04 to 3280, one way), needed; `conductor` (`copper`, the default, or `cca`), `min_impedance_ohm` (0.1 to 16, not above the nominal one), `amp_damping_factor` (0.1 to 1000000, default 200), `continuous_power_w` (0.001 to 100000), `routing` (`exposed`, the default, `in_wall`, `conduit` or `overhead_garage`), `jacket_rating` (`none`, the default, `cl2`, `cl3`, `cmr` or `plenum`) | `{applied,live_sound_changed,schema_version,kind,ok,status,severity,verdict,flags,length_m,length_ft,governing_impedance_ohm,round_trip_resistance_ohm,loss_db_nominal,loss_db_min,damping_factor_amp,damping_factor_speaker,cable_loss_pct,cable_loss_w,recommended_copper_awg,recommended_awg_meets_limits,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `cabling.evaluate_interconnect_run` | `topology` (`balanced_xlr`, `balanced_trs`, `unbalanced_rca` or `unbalanced_ts`), `source_impedance_ohm` (0.01 to 1000000), `capacitance_pf_per_m` (0.1 to 100000), `parallel_ac_exposure` (`none`, `near_120v_branch`, `near_240v_compressor_or_welder` or `fluorescent_ballast`) | exactly one of `length_m` (0.01 to 1000, one way) and `length_ft` (0.04 to 3280, one way), needed; `load_impedance_ohm` (1 to 100000000, default 10000) | `{applied,live_sound_changed,schema_version,kind,ok,status,severity,verdict,flags,length_m,length_ft,balanced,total_capacitance_pf,effective_resistance_ohm,corner_hz,attenuation_20khz_db,hum_risk,inputs,checks,recommendations,warnings,violations,safety_note}` |
| `cabling.audit_plan` | `plan` | | `{applied,live_sound_changed,schema_version,kind,ok,status,audited_kind,recomputed_severity,recomputed_verdict,checks,recommendations,warnings,violations,safety_note}` |

The argument schemas are flat: `plan` is `{"type": "object"}` with the fields `inputs` and `result`. What is inside is checked
by the operation.

- `severity` is `ok`, `warn` or `action_required`, `verdict` is `suitable`, `improve` or `do_not_use_as_is`, and `status` is
  `pass`, `warn` or `fail` to match. `ok` is false only for `fail`: a cable that must not be used as it is is such a result,
  not an error.
- The speaker run is judged at `governing_impedance_ohm`, the minimum impedance if it is given and otherwise the nominal one.
  A loss of more than 0.5 dB or a cable resistance of more than 5 % of that impedance is a warning, and a loss of more than
  1 dB makes `ok` false. `loss_db_min` is null without `min_impedance_ohm`, and `cable_loss_w` without `continuous_power_w`.
- `recommended_copper_awg` is the thinnest copper gauge that is large enough. If `recommended_awg_meets_limits` is false, not
  even that one, 10 AWG, is.
- `flags` of a speaker run may have `excessive_loss`, which makes `ok` false, and `undersized_gauge`, `cca_conductor` and
  `unrated_concealed_cable`, which alone are warnings. The last one is a run `in_wall` or `overhead_garage` with the jacket
  rating `none`, which is also what an unstated rating counts as.
- `attenuation_20khz_db` is positive for a loss: more than 0.5 dB is a warning, and 3 dB or more makes `ok` false. `hum_risk` is
  `low`, `moderate`, a warning, or `high`, which makes `ok` false.
- `flags` of an interconnect may have `treble_loss`, `long_unbalanced_run` (more than 5 m), `parallel_ac` and `hum_risk`.
  `parallel_ac` alone is no trouble: a short balanced line stands it.
- `cabling.audit_plan` takes the arguments of one of the other two as `inputs` and its whole result as `result`, and works it
  out again. Whatever is missing, malformed, different or marked as applied is a violation with `ok: false`, not an error.
- **`ok` of `cabling.audit_plan` says that the result is genuine, not that the cable is good.** An honest result with the
  status `fail` has `ok: true` with warnings; read `recomputed_severity` and `recomputed_verdict`, which are null if they could
  not be worked out.

Errors: `invalid_arguments` (schema, which includes the numbers and choices that are arguments, and a run without a length),
`invalid_request` (both `length_m` and `length_ft`, or a `min_impedance_ohm` above `nominal_impedance_ohm`; never for what is
in `plan`), `safety_violation` (a result that is not marked as not applied; none is returned).

The commands `garage-audio cabling speaker-run`, `interconnect` and `audit` do the same with one JSON file, `--input` with a
file, or `-` for the standard input: an object with these arguments, and for `audit` the plan itself (`inputs` and `result`)
or an object with only `plan`. `--json` prints the result as it is here, or `ok: false` with an `error`. Exit status: 0 if
`ok`, 1 if not or if the input cannot be read, 2 on a usage error or a refused value.

## Executable file/null measurement jobs (next journey)

Implemented additive manifest revision2: disposable pinned CamillaDSP4.1.3 FILE route,
one mono excitation → isolated left/right/sub software branch → physical test
index2/3/4. FILE-only diagnostics append three software probes after20 physical
channels (23-channel F32LE output); only the requested software/physical branch
may be nonzero, all other outputs exactlyzero. Native master -60, headroom -6,
ceiling -20; no production profile/service changes or device/FIFO/default opens.
Readiness adds `camilla_file_available` / `camilla_file_unavailable_reason`.
Manifest binds binary/version/hash, disposable config/route hash, formats and
fixed level policy. Evidence adds `native_file_render` with observed counts,
physical/software peaks/RMS/isolation, complete output/config/input hashes and
actual child exit. Hardware remains disabled; human approval still native127
fixture-only and unavailable on shared/container listener. `native_file_route`
contains `binary_version`, `binary_sha256`, `library_sha256`, `config_sha256`,
`route_sha256`, `channel`, `software_index`, `physical_index`,
`physical_channels:20`, `software_probe_channels:3`, `output_channels:23`,
`format:"F32_LE"`, `output_artifact`, min/max output frames, `master_db:-60`,
`output_fd_role:64`, `version_stdout_sha256`, `version_stderr_sha256`,
`headroom_db:-6`, `volume_ceiling_db:-20`, and no-production/no-hardware flags.
The fixed root-owned binary/library are hash/version checked; missing pin or
incompatible48000Hz plan returns `camilla_file_unavailable`, never the old
standalone synthetic renderer. No caller-controlled paths or loader environment.
LD_LIBRARY_PATH is fixed and passed only to owned Camilla/version children.

`evidence.native_file_render` includes `kind`, `source:"synthetic"`,
`measured_acoustically:false`, binary/library/version, input/output frame counts,
`output_channels:23`, `physical_peaks/rms` (20 values), `software_peaks/rms`
(3 values), requested indices, `all_other_outputs_exact_zero`, input/output/config
hashes, exit status, `native_child_exit_verified`, `native_pid` and policy fields.
Overall evidence binds `approved_manifest_sha256`. Explicit synthetic virtual
microphone normalization of known disposable -66 dB gain is recorded as
`synthetic_reference_normalization_db:66`; it is not calibration correction or
acoustic authority. Raw output independently proves actual -60 master/-6 headroom.
Native output is bounded by (approved frames+1024)*23*4 bytes. A9MiB reservation
is required before consume within existing32MiB job cap; operator archive may be
required. There is no eviction, apply, production-profile restore or resume.

Artifact admission walks anchored non-symlink directories; the generated job and
its parent must be private and owned. Fresh artifacts are created exclusively
with O_NOFOLLOW/O_CREAT_EXCL, mode0600. Existing symlinks, hardlinks, special files,
FIFOs or any preexisting execution output/log/receipt are rejected before write
or spawn. Original config/excitation/version evidence must be private single-link
regular files and match hashes. Camilla opens only inherited descriptor64 for
output and a sealed in-memory descriptor for approved config, never an arbitrary
output/config path. No existing job artifacts are truncated or resumed.
Normal job readback adds `descendant_reaping:{owned_pgid,reaped_descendants,
owned_group_children_reaped:true}`. Parent rescue subreaper lives outside the job
group and waits only on that group's adopted children, holding the execution
lease through reaping even after guardian SIGKILL or journal failure. Private
`parent-reap.json` independently retains shutdown proof if job journal is broken;
no stored PID enumerations or unrelated-process waits/kills are used.

Implemented contract: automation POST `/api/operations` adds `jobs.request`
`{session_id,position,channel,adapter?}` (adapter `file-null`, default; `hardware`
always denied), `jobs.get` `{id}`, `jobs.list` `{}`, `jobs.execute` `{id}`,
`jobs.cancel` `{id}`. Named MCP tools `measurement_request`, `measurement_read`,
`measurement_execute`, `measurement_cancel`, `measurement_history`; resource
`garage://measurement-jobs` and prompt `measurement_next_action` (no inference).
All use shared persisted server state and `{ok,result,error}`. Jobs return `id`,
`state`, `manifest`, `manifest_sha256`, `sound_disabled:true`,
`hardware_enabled:false`, `source:"synthetic"`, `next_action`, `progress`,
`approval` (public metadata only, never grant), `authority_consumed`,
`human_authority` (`provisioned`, `enrollment_available:false`,
`bootstrap_role:"automation"`, `fresh_auth_seconds:60`, `session_seconds:300`,
`origin_required`), `evidence?`, `guardian?`, `error?`, `history`.
`progress` is `{stage:<state>,terminal:<boolean>}`; `next_action` is a deterministic
instruction, not generated LLM chat. `jobs.request/get/execute/cancel` return one
full public job; `jobs.list` returns a bounded array (maximum 24 jobs / 32 MiB
artifacts). State changes retain server timestamp/reason history. Poll readback;
execute starts asynchronously and does not hold the application lock while the
child runs. Terminal fields include `owned_child_exit_verified` and
`child_exit_status`; guardian records owned-worker exit/deadline/parent loss.

Separate human endpoints (not MCP/generic operations): `/api/human/login`
`{user,password}`, GET `/api/human/session`, `/api/human/logout` `{}`,
`/api/human/approve` `{id,manifest_sha256}`, `/api/human/revoke` `{id}`. Human
cookie `garage_human`, separate short-lived CSRF/fresh authentication; login and
approval are allowed only on a standalone native file/null service whose listening
socket is bound **exactly 127.0.0.1**, with accepted actual socket local address
and peer both 127.0.0.1 and exact loopback Host/Origin. Wildcard/shared/container
listeners always deny, even with spoofed matching loopback Host/Origin, localhost
access, collapsed proxy peer or accidentally provisioned verifier. Channel is
checked before parsing human POST bodies. No 8099/new production listener is added.
Capabilities/status/jobs expose `human_approval_available` and
`human_approval_unavailable_reason`; jobs also include these in `human_authority`.
Production shared container reports false. UI must not transmit human credentials
when unavailable. Forwarded headers/Docker NAT cannot establish authority.
Bootstrap is always automation and cannot approve, enroll or elevate. No
enrollment endpoint or automatic provisioning; missing independently provisioned
private `GARAGE_HUMAN_AUTH_FILE` is a prerequisite, not fabricated consent.
Verifier must be outside application state and automation credential directory.
`/api/human/reauth` `{user,password}` requires current human cookie+human CSRF,
refreshes a 300-second session/60-second fresh-auth interval and revokes the old
session's authority. Login/reauth/session result is `{user,realm,role:"human",
csrf,expires_at,fresh_until}`. Approve/revoke returns the same full public job
shape. Logout returns `{logged_out:true}` and stops associated active child.
Automation login/session result additionally says `role:"automation"`; its CSRF
cannot approve. Human login is the only pre-auth human POST; every other human
POST requires separate human session+CSRF and exact same Origin/Host. No supplied
role/identity/realm/version/consent/grant fields are accepted.

States: awaiting_human → approved → running → completed/failed; cancellation,
revocation, expiry and restart invalidate authority. Exact canonical manifest
binds one position/channel, session revision, realm/server epoch, synthetic
device/calibration/map/timing, WAV format/frames/hash/peak/band/fades/pre/post,
setup/shutdown and total deadline, immutable ceiling/startup master/profile and
DSP generation/receipt hashes. One-use internal grant is durably consumed before
spawn and never returned to MCP. Session mutations, human logout/credential
changes, cancellation/revocation/restart invalidate it. Jobs execute actual owned
file/null children, with guardian deadline, parent-loss stop and global execution
serialization; hardware remains unconditionally disabled, no audio device opens.
An anonymous lifetime control pipe (writer retained only by owner) plus expected
owner/epoch binds guardian/worker admission; EOF denies/stops even if parent dies
before startup or a numeric PID is reused. Cancellation closes this channel and
signals the owned child **before** journal writes, with an in-memory revocation
tombstone preventing revival if writes fail; restart invalidates all old grants.
`journal_repair_required` may appear on projected revoked state after write failure.
Generated-ID bounded WAV/capture/evidence remain synthetic. Evidence does not
become a measured garage response, calibration correction or clock-quality proof.
The implemented offline job signal is mono PCM16LE at the session rate, one-second
-40 dBFS maximum log sweep, 0.05-second fades, 0.25-second pre/0.5-second post,
20–200 Hz sub / 20–1000 Hz mains. Exact quantized peak/frames/hash are in manifest.
Total hard deadline is 20 seconds inclusive of setup, computation and shutdown
budgets. No real-time playback occurs. Capture is a fixed explicitly synthetic
0.8 direct + 0.1 delayed24-sample file transform. Quality checks: exact WAV length/
format/reference hash, clipping <0.98 full scale, pre-noise ≤-50 dBFS. IR is a
shared-reference file/null-only estimate requiring excitation RMS 1e-6..0.02,
response RMS ≥1e-5, RMS gain ratio 0.02..4, response/pre-noise SNR ≥20 dB and
absolute normalized shared-reference correlation ≥0.5. Zero/near-zero or
uncorrelated noise-only captures are unsupported (`supported_ir:false`). These
checks do not establish microphone calibration or arbitrary room-IR support.
IR is a
zero-padded FFT regularized (1e-6 maximum excitation spectral power) band-limited
transfer estimate; evidence `checks`, `supported_ir`, `ir_kind`,
`ir_first_samples`, `transfer_points`, reference/capture hashes and warnings.
Calibration/timing/drift verification are false. It cannot validate a physical
microphone calibration or clock. Production native DSP/isolated FIFO graph is **not** exercised
by this disposable FILE adapter; future hardware bridge remains unavailable rather than
using direct ALSA/default-device fallbacks. Existing native policy is unchanged.

## Agent measurement workflow v1 (shared HTTP/MCP)
### Speaker output controls / music-first UI (intent 16 candidate)

Intent18 line candidate (`docs/normal-listening.md`): same MA provider domain,
explicit human1/2/4-hour scope and fixed fosi-line-v1 policy, unity master with
one −6dB headroom stage, flat separate stereo OUT3/4 and Fosi primary volume.
Fresh approval requires Fosi fully down; old gain actions/messages are rejected.
Zero/stopped preparation and MA10%
readback before internal confirmation. No auto song. Private typed normal messages
are normal-prepare/normal-heartbeat/normal-confirm; normal broker commands are
normal-open(hours,policy) and normal-state(state) on the same admitted controller
connection. No arbitrary caller role, gain, target, interval or renewal duration.
Independent10s liveness/absolute deadline/idle guardians; Pause muted≤10min, Stop
ends consent, 400ms native fade on user Resume. Root-only fixed-service reference
refresh closes old authority before current PID/namespace admission; no restored
approval. Dashboard status adds mode/transport/ma_volume_percent and verified
normal_listening_available, with saved speaker_control_configured clearly only
configuration metadata. No physical phone, music, SPL or acoustic success implied.

MA-owned attended-check candidate: see `docs/ma-attended-check.md`. A separate private
root-only Unix listener admits only the pinned MA process/namespace/provider assets.
It accepts fixed prepare/heartbeat/confirm/stop schemas, never caller actor/role/gain/
duration or raw DSP commands. MA revalidates real interactive session context; a
second explicit consent ACTION consumes one generation/session-bound native challenge.
Browser pairing cannot authorize this MA-owned window; dashboard/MCP cannot connect
to the private listener. No production approval, new gain or ordinary unlimited
listening is implied by installation or silent preparation.

These are not generic operations/MCP or the old FILE/null `/api/human` realm.
The internal preparation/action protocol remains guarded; UI no longer displays
browser codes or presents it as normal playback. Status includes `music` saved
configuration projection and `human_bridge_available:false` until a reviewed MA
human-session adapter is connected. No automatic role promotion. Player inventory
is monitored independently of finite DAC output; saved Spotify configuration is
not runtime authorization/music delivery proof. Native Stop/expiry closes output
and capture but leaves the independent project Squeezelite/PipeWire transport.
Preparation stops current transport audio (queue retained), requires stopped-mode
readback before capture, and never starts a song automatically.
Existing dashboard session remains `role:automation`. Same exact Host/Origin and
ordinary dashboard CSRF are required on speaker POSTs. All request bodies are
empty objects except Enable `{action}`. No role, duration, gain or output fields.

Explicit `GARAGE_TRUSTED_LAN_AUTHORITY` enables no-lock ordinary access only for
one accepted private LAN authority (never localhost, wildcard or public address).
GET `/api/session` automatically issues ordinary automation-level HttpOnly
SameSiteStrict cookie/CSRF for that authority, not human listening authority.
Other authorities/default mode still require token login. LAN-issued sessions
cannot cross authorities. Up to128 live sessions/60new LAN admissions per minute;
expired sessions prune without evicting existing users. Ordinary data is available
to LAN users by explicit choice. POSTs still require exact Origin/sessionCSRF;
Host/Origin/cross-site Fetch Metadata and body bounds apply to all routes.
No `/api/phone` unlock/enrollment endpoints; no automatic Setup/pairing/sound.

* POST `/api/speakers/session`: create/resume separate native possession session;
  HttpOnly `garage_speakers_v1`, SameSite=Strict, Path=/api/speakers, 600s. Returns
  separate CSRF/public pending browser code, never the cookie in JSON. Duplicate
  cookies/headers fail closed; cookie scope does not isolate other same-IP ports.
* GET `/api/speakers/status`: live controller phase/generation, fixed OUT3/4,
  −60dB, seconds remaining, observed real Slimproto registration, paired/code
  metadata. No password/account/provider state or authority values are returned.
* POST `/api/speakers/setup`: separate possession/CSRF; administrative fixed
  zero-output/muted setup of the real native player, never a sound grant.
* POST `/api/speakers/action`: paired browser only, separate CSRF and actually
  prepared/registered generation; fresh one-use 30s Enable action.
* POST `/api/speakers/enable`: paired possession, separate CSRF, exact one-use
  action and prepared generation; fixed native −60dB/120s stereo window only.
* POST `/api/speakers/stop`: authenticated automation may reduce authority;
  bypasses long setup/DSP locks; reports `stopping` until actual exit verified.

Pairing exists only on separate root-only native administration IPC, not HTTP.
Only a genuinely user-returned public pending code permits root pairing; pairing
alone grants no sound. Agents cannot pair their own production browser or Enable.
The accepted trusted-home-LAN HTTP threat model does not defend against LAN
interception/modification. No TLS, password or event.isTrusted authority claim.
Root-controller restart invalidates every pairing/action and never resumes.
Ordinary `/api/logout` revokes its own associated speaker possession/actions and
stops that browser's owned window before clearing both cookies. The narrow
speaker cookie is not sent on the logout path, so the server associates it during
speaker session create/resume. Revocation failure rejects logout and preserves
the ordinary session/Stop; other-browser logout does not stop another owner.
Setup is rejected while any native shutdown is in progress or unverified.
`phone-start` admits an independent native pidfd/deadline guardian before producer
startup; bounded stable-zero readiness polling precedes `phone-prepare` without
resetting the early deadline or granting sound.
See `docs/phone-speaker-controls.md` for native guardian and installation scope.
This section describes a candidate; deployed/device acceptance is recorded
separately, never inferred from local tests.


Algorithm, limitations and executable checks: [measurement workflow](docs/measurement-workflow.md).

New operations use the existing authenticated POST `/api/operations` envelope;
no new unauthenticated route. `calibration.plan` `{name,positions?,channels?,sample_rate?,orientation?,target?}`
creates a persisted session and returns its full record. Defaults: positions
`["seat"]`, channels `["left","right","sub"]`, 48000 Hz, orientation `90`,
target `server-umik-umc` (alternative `laptop-rew`). `calibration.get` `{id}`
reads that session. `calibration.analyze` `{id}` analyzes imported responses;
`calibration.propose` `{id}` stores an offline cut-only proposal and electrical
validation; `calibration.cancel` `{id}` terminally cancels workflow. Import with
the existing `measurements.import` operation and the returned session `id`.
Explicit named MCP tools: `calibration_create_plan`, `calibration_readback`,
`calibration_analyze`, `calibration_propose`, `calibration_cancel`,
`calibration_import_response` (same import schema).

Workflow records include `workflow_version:1`, `state` (planned/imported/analyzed/
proposed/cancelled), `plan`, `analysis?`, `proposal?`, and `sound_disabled:true`.
No hardware approval, microphone capture, play, sweep execution or apply route is
implemented here. The separate file/null job workflow above is synthetic only.
The plan is a bounded offline specification, not proof of connected hardware.
Response metadata additionally supports `source` (`measured`/`synthetic`),
`calibration_sha256`, `calibration_applied`, `timing_quality`
(`unknown`/`unverified`/`verified`), `clock_drift_ppm`, `microphone_serial`.
Workflow analysis requires explicit source, matching sample rate/orientation,
calibration hash/applied status, named channel/position and timing reference/
quality. Unknown timing or absent drift remains magnitude-only: no inferred
phase, delay, crossover, clock synchrony or acoustic success. Synthetic labeling
propagates through analysis/proposal; originals remain retained.

Analysis `analysis_revision:2` adds `timing.clock_drift_ppm_by_file` and
`timing.quality_by_file`, and `proposal_eligibility` with `eligible`,
`maximum_known_absolute_drift_ppm:100`, `high_drift_file_ids`,
`compensation_supported:false`. Known absolute drift >100 ppm blocks proposal
with `clock_quality_required`; analysis/originals remain available. This is a
conservative policy, not independent synchronization proof. Unknown drift remains
provisional magnitude-only with persistent warning. No compensation provenance
is accepted or assumed. Old persisted analyses require fresh analyze before
propose (`analysis_required`). UI should render analysis/proposal warnings and
eligibility honestly, rather than treating unknown timing as verified.

Freshness applies to **all** session readbacks (`calibration.get`, `sessions.get`,
`sessions.list`) and mutation responses, not just recomputation. Proposals also
carry `analysis_revision:2`. A stale analysis OR stale proposal causes both
derived payloads to be omitted, `analysis_available:false`,
`proposal_available:false`, `derived_results_superseded:true`, and effective
state `imported` (or `planned` if there are no imports). Cancelled stays cancelled.
The projection adds `derived_results_warning`, `derived_results_requirements`,
and `recompute_required:true` except for cancelled sessions. Next action is
`calibration.analyze` then `calibration.propose`. Original imports and private
stored historical results are retained, but old `validation_passed` fields are
never returned as current. Fresh results set `derived_results_superseded:false`
and `recompute_required:false`. Legacy non-workflow sessions remain compatible.
Lightweight manifests carry `projection_version:1`, `analysis_revision` and
`proposal_analysis_revision` (null when superseded). Older manifests are refreshed
once using existing bounded private session retrieval, maximum 128 sessions /
4 MiB per record / existing 32 MiB aggregate storage; no unbounded migration.
Status does not parse session curves/manifests or advertise per-session derivative
availability. It stays `calibration.state:"unverified"` and adds current
`analysis_revision` / `derived_results_validity` describing revision-gated reads.

All five workflow operations return `{ok:true,result:<full session>,error:null}`.
The session has `id`, `name`, `metadata`, `created_at`, `files`, plus workflow
fields above. Import returns only the newly appended file (existing compatibility),
with `id`, `filename`, `format`, `points`, `original_text`, `sha256`, `metadata`,
`interpretation`, `headers`, `calibration_applied` (parser does not apply mic EQ).
Metadata's `calibration_applied` records the source-export claim separately.
List manifests have `analysis_available`/`proposal_available` flags but omit those
large derived curves; `calibration.get` gives full details. UI should show source
label from `analysis.source`/`proposal.source` and each file's `metadata.source`;
missing file source is unverified, not measured. `analysis.channels[channel]`
contains `points` with frequency_hz/db/minimum_db/maximum_db/spread_db,
`normalization_offsets_db`, `file_ids`, `positions`, `position_curves` (per-file
`file_id`, `position`, normalized log-grid `points` and native-band `import_points`
plus band endpoints). `proposal.channels[channel]`
contains `peq` (freq/q/gain), `electrical_points`, `maximum_electrical_db`,
`validation_passed`, `predicted_normalized_points`, `useful_cut_available`,
`selection_message`, `skipped_candidates`, `target_fit`. `target_fit` includes
`target_db:0`, `before`/`after` with `aggregate_rms_db` and per-file `positions`
(`file_id`, `position`, `grid_rms_db`, `import_rms_db`),
`nonworsening_each_position:true`, `aggregate_improved`. Width-aware bounded cuts
are accepted only if predicted aggregate RMS improves and no position worsens
on either grid or native-band samples. Zero cuts are an honest valid outcome,
not proof of acoustic improvement. Proposal `applied` and
`verified_acoustically` are always false. Prediction and electrical curves
must never be rendered as measured after-results.

Minimal fixture sequence (explicitly **synthetic**, not real measurement):
1. `calibration.plan` `{name:"Synthetic demo",channels:["left"]}` → session `id`.
2. `measurements.import` `{session_id:id,filename:"synthetic.txt",format:"rew-response",
   text:"20 70\n40 70\n80 76\n100 78\n120 76\n200 70\n500 70\n1000 70",
   metadata:{source:"synthetic",channel:"left",position:"seat",sample_rate:48000,
   orientation:"90",calibration_sha256:"<64 lowercase hex fixture hash>",
   calibration_applied:true,timing_reference:"unknown synthetic fixture",timing_quality:"unknown"}}`.
3. `calibration.analyze` `{id}` → state analyzed and source synthetic.
4. `calibration.propose` `{id}` → state proposed, offline bounded cuts.
5. `calibration.get` `{id}` → persisted identical readback.

Unmatched/missing/duplicate positions or incomplete provenance return
`measurement_quality_required`; propose before current analysis returns
`analysis_required`. Cancel is terminal (`workflow_cancelled` for mutations),
but get/readback remains allowed. New imports clear previous analysis/proposal,
requiring fresh analysis. No supplied path, sound approval or execution argument
is accepted. Plan limits: 1–8 unique named positions, 1–3 unique channels;
sample rates 44100/48000/96000 and orientation 0/90 only. Legacy metadata can
retain other supported rates; versioned workflow only uses these rates.

The native application defaults to loopback8098. Container publication is restricted
to loopback and explicitly authorized private LAN IPv4 `192.0.2.10:8098` for
trusted home-Wi-Fi phone access; no wildcard/public bind. LAN HTTP is not encrypted.
`GARAGE_APP_TOKEN_FILE` refers to a private mode-0600 bootstrap token file. GET
`/` serves `web/index.html`; static files under `/assets/` are restricted to `web/`.
POST `/api/login` with JSON `{token}` exchanges the user-entered token for an
HttpOnly SameSite=Strict session cookie and returns `{ok:true,result:{csrf}}`.
Tokens must never be placed in URLs. GET `/api/session` returns the session CSRF
token. POST `/api/logout` revokes the session. POSTs require exact same-origin
Origin and `X-CSRF-Token` (except login). Host must exactly match configured
`localhost:8098`, `127.0.0.1:8098`, or authorized `192.0.2.10:8098`;
no wildcard authorities/CORS. JSON only; request body maximum 1 MiB.

GET `/api/status` requires session authentication. POST `/api/operations` accepts
`{operation,args}`. All responses use `{ok,result,error}`; error is null on
success or `{code,message,requirements:[...]}` on failure. No exception/credential
strings are returned. An unavailable broker is not simulated hardware success.

Operation names and arguments (unknown fields rejected):

* `status`, `capabilities`, `sessions.list`, `profiles.list`: `{}`
* `sessions.create`: `{name,metadata?}`; metadata fields: room, position, channel,
  profile, sample_rate, orientation, timing_reference, notes. Returns a session.
* `sessions.get`: `{id}`
  Detailed retrieval is bounded to 4 MiB per persisted record. `sessions.list`
  uses lightweight manifests: file metadata/hash/point_count, never original text
  or point arrays. Status counts files without parsing measurement records.
* `measurements.import`: `{session_id,filename,format,text,metadata?}`;
  format = `rew-response` or `mic-calibration`. Plain UTF-8 numeric frequency,
  dB, optional phase rows; REW comments/header lines accepted. No MDAT or arbitrary
  path access. Original bytes and SHA256 provenance retained. Returns file record
  including points `{frequency_hz,db,phase_deg?}`. Text limit 256 KiB / 20000 rows.
  UTF-8 BOM is preserved in original text/hash but removed from the parsing view.
  Comments begin `*`, `#`, `;`, `//`; recognized REW frequency/calibration and mic
  sensitivity headers are accepted. Unknown nonnumeric lines and nonfinite data
  in any column are rejected, not silently skipped.
* `measurements.compare`: `{session_id,before_id,after_id}`; measured curves only,
  no inferred correction or delay. Returns both original point series.
* `profiles.save`: `{profile}`; existing strict left/right/sub profile schema,
  gains and EQ cut-only. Stores offline; does not apply hardware.
* `profiles.get`, `profiles.preview`, `profiles.apply`: `{id}`; preview is only
  electrical magnitude response, never predicted/measured acoustic response.
* `profiles.import_rew`: `{id,channel,text}`; existing strict cut-only ON PK
  importer; produces a newly stored offline profile.
* `profiles.edit`: `{id,channel?,gain?,mute?,delay_ms?,invert?,peq?,crossover_hz?,sub_trim?,peq_bypass?}`;
  creates a NEW offline profile, preserving source. Channel is left/right/sub and
  required only when channel fields are supplied. gain -60..0 dB, mute/invert
  booleans, delay_ms 0..50 (explicit value, never inferred), peq maximum ten
  `{freq:20..20000,q:0.1..20,gain:-20..0}` cuts; crossover_hz 40..160,
  sub_trim -30..0, peq_bypass boolean. At least one edit required. Apply separately
  via `profiles.apply`, which mutes first and never restores unmute.
  Profiles.list uses lightweight manifests without original REW source text.
  Aggregate record/manifest storage is capped at 32 MiB, each detailed record at
  4 MiB, sessions/profiles at 128 each, imports at 32 per session. Limit violations
  return `storage_limit` with archive/new-session guidance; no silent truncation,
  eviction or deletion. A comparison returns only the two selected file records
  from a bounded session, never unbounded histories.
* `dsp.mute`: `{}`; `dsp.volume`: `{db}` range -90..-20;
  `dsp.sub_trim`: `{db}` range -30..0. These forward only narrow broker operations.
* `playback.status`: `{}`; `playback.queue`: `{player_id}`; official MA adapter,
  operator-provided private `MA_TOKEN_FILE`; missing credential is actionable.
* `playback.pause`, `playback.stop`: `{player_id}`; official adapter, only the
  operator-configured `GARAGE_MA_PLAYER_ID` target is allowed.
* `playback.play`: `{player_id}`; request official MA queue play.
* `playback.play_url`: `{player_id,url}`; URL is bounded HTTP(S) without embedded
  credentials, fragment or whitespace. Future authorized execution must use
  official MA `play_media(..., option=QueueOption.REPLACE)`, NOT fetch the URL in
  this application. No network fetch or playback occurs in the current locked
  implementation. This is not SSRF authorization for future implementations.
* `playback.play`, `playback.play_url`, `playback.next`, `playback.clear`, `dsp.unmute`, `commissioning.start`:
   unavailable: separate trusted attended hardware authority is not implemented;
   file/null job approval never grants it. Agent
  supplied presence strings cannot grant it. `calibration.guide` returns steps.

MCP stdio uses the pinned official Python SDK. It authenticates to this same HTTP
service through the configured bootstrap credential reference, not a second state
store. Tools expose the same operations; resources expose status/capabilities.
All state mutations are serialized under a process-independent file lock; storage
uses generated IDs and atomic private files. No supplied URLs, shell commands,
raw DSP endpoints, paths or consent attestations are accepted.

Hardware volume/sub/profile operations explicitly mute through the broker first;
failure to mute aborts the mutation. They never send restore-unmute authority.
Comparison accepts only two rew-response records belonging to the same session;
timing metadata alone never establishes delay. `GARAGE_APP_AUTHORITIES` is a
comma-separated exact host:port allowlist: loopback and the explicitly authorized
private LAN IPv4 address above. Other hosts/origins are rejected. Origin must equal
the actual request Host, including login. `GARAGE_APP_BIND=0.0.0.0` is only for the
isolated container with explicit host loopback/private-LAN publication; native
default remains 127.0.0.1. `MA_URL` accepts only fixed operator
endpoints http://127.0.0.1:8095 or http://music-assistant:8095. HTTP and MCP each
need an independently accessible private owned non-symlink token reference.
`capabilities.operations[*].input_schema` provides exact JSON schemas with
`additionalProperties:false`, required fields, enums and bounds. MCP exposes
explicit typed `playback_play`, `playback_play_url`, `profile_edit` tools alongside
`garage_operation`, `garage_status`, `garage_capabilities`, plus calibration/job
tools above (17 tools total), three resources and one next-action prompt.
MCP validates raw wire arguments against the published schemas before SDK
conversion: additional fields, numeric strings, booleans in numeric fields and
extra PEQ keys return structured `invalid_arguments`, not coerced/discarded data.
Unicode login credentials and CSRF values return bounded 401/403 JSON errors;
generated credentials are ASCII only.
Current sound tools always return `attended_authority_required`: enabling them
requires implementing independent trusted human approval, bounded duration and
revocation, then rechecking operator credential, commissioned allowlisted target
and hardware safety. No caller presence string substitutes for those checks.
Full pinned dependencies require Python 3.13 or later because the preserved
music-assistant-client 1.6.0 requires it. MCP SDK is pinned at 1.30.0.
# Additive offline commissioning-proof operations (v1, source only)

The shared strict operation boundary adds three operations, automatically exposed
by generic MCP `garage_operation`; dedicated MCP tool count is unchanged.
No deployment, UI, sound, human authority or device/capture change is implied.

- `commissioning_proof.freeze {spec}` creates an immutable prospective protocol.
- `commissioning_proof.analyze {id,pairs}` finalizes one immutable receipt.
- `commissioning_proof.get {id}` returns current readback with stale-result guards.

All IDs are generated 32-hex store IDs, not paths. Unknown fields are rejected.
`spec` requires: `listening_profile_id`, `baseline_profile_id`,
`guided_profile_id`, `rollback_profile_id`, `proposal_session_id`, `fit_sources`
(1–24 `{session_id,file_id}` references), distinct `baseline_session_id` and
`guided_session_id` (empty legacy sessions), `channels` (unique 1–4 of
left/right/sub/combined), strictly increasing `grid_hz` (2–256 unique values,
20–20000), `target_db`, `reference_offset_db` (finite -150…150), `chain`,
`minimum_improvement_db`, `maximum_worsening_db`, `maximum_level_change_db`
(0…20), `minimum_noise_margin_db` (0…80), `capture_budget` (integer 1…128).
The budget covers exact fit-source count plus both condition slot counts; extra
condition imports are rejected, not ignored. It cannot verify external captures.

`chain` requires `microphone_serial`, `calibration_sha256` (64-hex), `sample_rate`
(44100/48000/88200/96000/176400/192000), `orientation` (0/90 strings),
`setup_id`, finite `hardware_gain_db` (-120…120), `transport_normalization:"off"`,
`timing_reference`. All other text is nonempty and at most 120 characters.
This source-chain statement is not calibrated SPL or verified-clock proof.

`pairs` has at most32 entries, exactly one for each frozen verify-position/channel:
`{position,channel,baseline:{session_id,file_id},guided:{session_id,file_id},
baseline_qc,guided_qc}`. Each QC object requires `provenance`
(`operator-export-attestation`/`unknown`), `clipped` (boolean/`unknown`),
`noise_margin_db` (-100…150), `level_chain_known` (boolean), and exact `chain`.
An unknown QC value is not a pass. Timing quality remains import provenance;
unknown timing is permitted for magnitude-only comparison, never phase inference.

Success readback includes protocol/receipt digests, fixed spec/positions,
`required_capture_count`, `stale`, `report_available`, and report or null.
Reports include per-slot fixed-reference RMS/peak/variation/bin-worsening,
level-change/attenuation/curves, aggregate improvement, QC issues,
`combined_system_imports_complete`, and recommendation keep/reject/inconclusive.
All readbacks retain `verified_acoustically:false`, `applied:false`,
`sound_disabled:true`. `rollback_reference` is metadata; `rollback_performed:false`.
Changed references hide stale reports but preserve persisted receipts. Re-finalize
with changed pairs returns `proof_immutable`; stale references `proof_stale`;
early imports `protocol_order`; missing pairs `pairs_incomplete`; extra captures
`budget_exceeded`; chain mismatch `source_chain_mismatch`; incomplete coverage
`band_missing`; invalid/unverified/synthetic/reused imports `source_invalid`.
Existing strict argument/storage/not-found errors remain applicable.

Fixtures may exercise self-reported measured paths but never establish actual
measurement. Independent physical capture, attended apply, calibrated level and
real 2.1 benefit require separate evidence. See measurement-workflow.md for order.
# Additive quiet-journey bridges (source update)

`candidates.save {baseline_id,proposal_session_id,name}`: all IDs 32-hex, name
nonempty <=120 characters. Requires current supported validated cut-only proposal
and an explicitly selected non-derived baseline with PEQ bypass off. Saves a new
offline profile with existing + proposed filters under the existing ten-per-channel
cap. Copies baseline crossover/delay/polarity/channel gain; compiler -6dB headroom
is not subtracted twice. Returns candidate provenance hashes, source kind,
`candidate_stale:false`, `applied:false`, `verified_acoustically:false`. Profile
list/get revalidate baseline/proposal snapshots and mark stale candidates.
Bad/stale/unsupported sources return `candidate_source_invalid`; profile/schema/
filter caps retain strict validation errors. No provider or sound operation occurs.
Synthetic proposals retain synthetic provenance, never become measured truth.

`commissioning_proof.list {listening_profile_id}`: profile-scoped bounded saved
protocol summaries sorted newest first, with id, frozen_at, protocol hash, current
stale/report-available state and recommendation or null. Readback retains all
existing freeze/fit/provenance/QC/coverage/immutable constraints; no stale candidate
or expired proposal can acquire a current verification report. Generic MCP exposes
both bridges through garage_operation; no additional dedicated tools are added.

The frontend forms are deterministic guidance, not live chat or AI inference.
QC/export/chain inputs are explicit self-reported declarations; no checkbox or
form can independently authenticate hardware/capture/human presence. Existing
SDK0.23.1 provider-disabled state and authenticated/same-origin/CSRF boundaries
remain unchanged. Updates require separately frozen/deployed acceptance.
