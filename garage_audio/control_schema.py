"""Tools that ``ControlBridge`` offers on top of ``capability_registry.REGISTRY`` (stdlib only)."""
from .capability_registry import CONTROL, READ, CapabilityRegistry, ToolSpec, obj

DIAGNOSTIC_TOOLS = (
    ToolSpec('diagnostics_analyze', 'system',
             'Find why there is no sound, in one call. Reads the device worker, DSP configuration, Music Assistant, '
             'sound cards, measurement and recovery state, and returns the root cause, the evidence and what to do. '
             'Use it first when the user says "no sound" or "playback is not working".',
             obj({'include_logs': {'type': 'boolean', 'description': 'Also look for known fault codes in recent host '
                                   'logs. Default true; needs the host service.'}}),
             READ, 'bridge:diagnostics_analyze'),
    ToolSpec('diagnostics_remediate', 'system',
             'Diagnose, apply only the known-safe fixes, then diagnose again. It can unmute, abort a measurement that '
             'blocks playback, revert a broken configuration trial and request one stack recovery. Returns before, '
             'after and every action taken or skipped.',
             obj({'dry_run': {'type': 'boolean', 'description': 'Only report what would be done. Default false.'}}),
             CONTROL, 'bridge:diagnostics_remediate',
             'Never sets a volume, starts playback, edits EQ or changes a limit. A recovery may restart the stack, '
             'only while nothing plays.'),
)


def extend(registry):
    """A new registry with the specs of ``registry`` plus the tools above that it does not have yet."""
    specs = list(registry)
    present = {spec.name for spec in specs}
    return CapabilityRegistry([*specs, *(tool for tool in DIAGNOSTIC_TOOLS if tool.name not in present)])
