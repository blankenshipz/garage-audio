"""Data-driven hardware profiles: which USB interface, which PCM format, which outputs.

Standard library only, and metadata only: nothing here opens, probes or enumerates a
sound device. A profile describes a MODEL. The per-install identity (USB serial, actual
ALSA card id) is supplied by the caller when a profile is copied into the root-owned
device policy, so the runtime never has to search for or guess a device.
"""
from dataclasses import dataclass, fields
import os
from pathlib import Path
import re
import sys
from .host_config import CARD_ID, MAX_PCM, USB_ID, strict_json, validate_device_identity

SCHEMA = 1
STATUSES = ('verified', 'community', 'generic')
GENERIC_STEREO = 'generic-usb-stereo'
GENERIC_MULTICHANNEL = 'generic-usb-multichannel'
# ALSA sample format -> the name the CamillaDSP ALSA backend uses for the same layout.
# These are the names of the pinned CamillaDSP 4.x (backend_alsa.md in vendor/dsp source).
# The older S16LE / S24LE3 / S24LE / S32LE / FLOAT32LE spellings are rejected by 4.x.
ALSA_TO_CAMILLA = {
    'S16_LE': 'S16_LE',
    'S24_3LE': 'S24_3_LE',
    'S24_LE': 'S24_4_LE',
    'S32_LE': 'S32_LE',
    'FLOAT_LE': 'F32_LE',
}
MAX_CHANNELS = 64
MAX_RATE = 768000
MAX_BYTES = 16384
SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
IDENTITY_KEYS = ('vendor', 'product', 'serial', 'binding', 'alsa_card', 'pcm')
# Device policy version 2 (the root-owned docker-device.json). Narrower than a profile:
# one device, two to four outputs, and only what the audio pipeline can drive.
POLICY_KEYS = ('version', 'identity', 'capabilities', 'device_uid', 'device_gid', 'outputs')
POLICY_CHANNELS = (2, 32)
POLICY_RATES = (44100, 192000)
POLICY_OUTPUTS = (2, 3, 4)
# Speaker layouts by output count, in routing order (audio_config.LAYOUTS; a test compares them).
# Four sockets alone do not say which ones drive tweeters, so root has to declare the layout.
POLICY_LAYOUTS = {2: ('2.0',), 3: ('2.1',), 4: ('2.2', 'bi-amp')}


def alsa_to_camilla_format(fmt):
    """CamillaDSP name for an ALSA sample format; ValueError if it is not in the table."""
    if not isinstance(fmt, str) or fmt not in ALSA_TO_CAMILLA:
        raise ValueError(f'unsupported ALSA sample format {fmt!r}; expected one of '
                         + ', '.join(ALSA_TO_CAMILLA))
    return ALSA_TO_CAMILLA[fmt]


def _integer(value, key, low, high):
    # type() on purpose: True and 2.0 are not channel counts.
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{key}: integer from {low} to {high} required')
    return value


def _text(value, key, pattern=None):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{key}: non-empty string required')
    if pattern is not None and not pattern.fullmatch(value):
        raise ValueError(f'{key}: malformed value {value!r}')
    return value


def _sequence(value, key):
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError(f'{key}: non-empty list required')
    return tuple(value)


def _outputs(value, key, channels, minimum=2):
    result = _sequence(value, key)
    for output in result:
        _integer(output, key, 1, channels)
    if len(set(result)) != len(result):
        raise ValueError(f'{key}: duplicate outputs')
    if len(result) < minimum:
        raise ValueError(f'{key}: at least {minimum} outputs required')
    return result


def validate_policy_v2(value):
    """The one version 2 device policy schema (pure): used to write policies and to load them."""
    if not isinstance(value, dict) or set(value) - {'profile_id', 'layout'} != set(POLICY_KEYS):
        raise ValueError('device policy version 2: keys ' + ', '.join(POLICY_KEYS)
                         + ' (and optional profile_id, layout) required')
    if type(value['version']) is not int or value['version'] != 2:
        raise ValueError('version: 2 required')
    validate_device_identity(value['identity'])
    capabilities = value['capabilities']
    if not isinstance(capabilities, dict) or set(capabilities) != {'channels', 'format', 'samplerate'}:
        raise ValueError('capabilities: exactly channels, format and samplerate required')
    channels = _integer(capabilities['channels'], 'capabilities.channels', *POLICY_CHANNELS)
    try:
        alsa_to_camilla_format(capabilities['format'])
    except ValueError as error:
        raise ValueError(f'capabilities.format: {error}') from None
    _integer(capabilities['samplerate'], 'capabilities.samplerate', *POLICY_RATES)
    for key in ('device_uid', 'device_gid'):
        _integer(value[key], key, 1, 2**32 - 2)  # never root; 2**32-1 means "unchanged" to chown
    if not isinstance(value['outputs'], list):
        raise ValueError('outputs: list required')
    if len(_outputs(value['outputs'], 'outputs', channels)) not in POLICY_OUTPUTS:
        raise ValueError('outputs: 2, 3 or 4 outputs required')
    layouts = POLICY_LAYOUTS[len(value['outputs'])]
    if 'layout' in value:
        if not isinstance(value['layout'], str) or value['layout'] not in layouts:
            raise ValueError(f"layout: {' or '.join(layouts)} required with {len(value['outputs'])} outputs")
    elif len(layouts) > 1:
        raise ValueError(f"layout: required with four outputs ({' or '.join(layouts)})")
    if 'profile_id' in value:
        _text(value['profile_id'], 'profile_id', SLUG)
    return value


def policy_layout(policy):
    """Speaker layout of a validated device policy of either version; None without a policy."""
    if policy is None:
        return None
    return policy.get('layout') or POLICY_LAYOUTS[len(policy['outputs'])][0]


@dataclass(frozen=True)
class Match:
    """How to recognise the model. Every field except pcm is optional."""
    vendor: str | None = None
    product: str | None = None
    alsa_card: str | None = None
    alsa_card_pattern: str | None = None
    pipewire_node_pattern: str | None = None
    pcm: int = 0
    products: tuple[str, ...] | None = None  # one model sold under several USB product ids

    def __post_init__(self):
        for key, pattern in (('vendor', USB_ID), ('product', USB_ID), ('alsa_card', CARD_ID)):
            if getattr(self, key) is not None:
                _text(getattr(self, key), 'match.' + key, pattern)
        if self.product is not None and self.vendor is None:
            raise ValueError('match.product: requires match.vendor')
        if self.products is not None:
            products = _sequence(self.products, 'match.products')
            for item in products:
                _text(item, 'match.products', USB_ID)
            if len(set(products)) != len(products):
                raise ValueError('match.products: duplicate values')
            if self.vendor is None:
                raise ValueError('match.products: requires match.vendor')
            if self.product is not None:
                raise ValueError('match.products: excludes match.product')
            object.__setattr__(self, 'products', products)
        for key in ('alsa_card_pattern', 'pipewire_node_pattern'):
            if getattr(self, key) is not None:
                try:
                    re.compile(_text(getattr(self, key), 'match.' + key))
                except re.error as error:
                    raise ValueError(f'match.{key}: invalid regular expression: {error}') from None
        _integer(self.pcm, 'match.pcm', 0, MAX_PCM)

    def rank(self, vendor=None, product=None, alsa_card=None, pipewire_node=None):
        """Specificity of the match: 4 is vendor+product, 1 is PipeWire node only, 0 is none."""
        # A supplied USB id that contradicts the profile rules it out at every level: a
        # familiar card name does not make a different device this model.
        products = self.products or ((self.product,) if self.product else ())
        if (vendor and self.vendor and vendor != self.vendor) \
                or (product and products and product not in products):
            return 0
        same_vendor = bool(vendor and self.vendor)
        if same_vendor and product and products:
            return 4
        if alsa_card and (alsa_card == self.alsa_card or (
                self.alsa_card_pattern and re.search(self.alsa_card_pattern, alsa_card))):
            return 3 if same_vendor else 2
        if pipewire_node and self.pipewire_node_pattern \
                and re.search(self.pipewire_node_pattern, pipewire_node):
            return 1
        return 0


@dataclass(frozen=True)
class Playback:
    """Default PCM parameters, plus the alternatives the hardware may offer.

    Omitted supported_* lists mean "only the default".
    """
    channels: int
    format: str
    rate: int
    supported_formats: tuple[str, ...] | None = None
    supported_rates: tuple[int, ...] | None = None
    supported_channels: tuple[int, ...] | None = None

    def __post_init__(self):
        def channels(value, key):
            return _integer(value, key, 1, MAX_CHANNELS)

        def rate(value, key):
            return _integer(value, key, 8000, MAX_RATE)

        def sample_format(value, key):
            try:
                alsa_to_camilla_format(value)
            except ValueError as error:
                raise ValueError(f'{key}: {error}') from None

        for name, plural, check in (('channels', 'supported_channels', channels),
                                    ('format', 'supported_formats', sample_format),
                                    ('rate', 'supported_rates', rate)):
            default, supported = getattr(self, name), getattr(self, plural)
            check(default, 'playback.' + name)
            supported = (default,) if supported is None else _sequence(supported, 'playback.' + plural)
            for item in supported:
                check(item, 'playback.' + plural)
            if len(set(supported)) != len(supported):
                raise ValueError(f'playback.{plural}: duplicate values')
            if default not in supported:
                raise ValueError(f'playback.{plural}: must include the default {name}')
            object.__setattr__(self, plural, supported)


@dataclass(frozen=True)
class HardwareProfile:
    """One validated, immutable interface model. Output numbers are 1-based, as labelled."""
    schema: int
    id: str
    name: str
    status: str
    match: Match
    playback: Playback
    outputs: tuple[int, ...]
    sub_outputs: tuple[int, ...] | None = None
    capture_optional: bool = True
    notes: str = ''

    def __post_init__(self):
        if type(self.schema) is not int or self.schema != SCHEMA:
            raise ValueError(f'schema: version {SCHEMA} required')
        _text(self.id, 'id', SLUG)
        _text(self.name, 'name')
        if self.status not in STATUSES:
            raise ValueError('status: one of ' + ', '.join(STATUSES) + ' required')
        if not isinstance(self.match, Match) or not isinstance(self.playback, Playback):
            raise ValueError('match and playback: Match and Playback values required')
        outputs = _outputs(self.outputs, 'outputs', self.playback.channels)
        object.__setattr__(self, 'outputs', outputs)
        if self.sub_outputs is not None:
            sub = _outputs(self.sub_outputs, 'sub_outputs', self.playback.channels)
            if len(sub) <= len(outputs) or sub[:len(outputs)] != outputs:
                raise ValueError('sub_outputs: must be outputs followed by the subwoofer output(s)')
            object.__setattr__(self, 'sub_outputs', sub)
        if type(self.capture_optional) is not bool:
            raise ValueError('capture_optional: true or false required')
        if not isinstance(self.notes, str):
            raise ValueError('notes: string required')

    @classmethod
    def from_dict(cls, value):
        """Validate decoded JSON. Unknown and missing keys are errors, never ignored."""
        value = dict(_section(cls, value, 'profile'))
        value['match'] = Match(**_section(Match, value['match'], 'match'))
        value['playback'] = Playback(**_section(Playback, value['playback'], 'playback'))
        return cls(**value)

    def alsa_device(self, card=None, pcm=None):
        """Exact hw: name. A profile without a fixed card id needs the actual one passed in."""
        card = self.match.alsa_card if card is None else card
        if card is None:
            raise ValueError(f'profile {self.id} does not fix an ALSA card id; pass card=')
        _text(card, 'card', CARD_ID)
        pcm = _integer(self.match.pcm if pcm is None else pcm, 'pcm', 0, MAX_PCM)
        return f'hw:CARD={card},DEV={pcm}'

    def camilla_format(self):
        return alsa_to_camilla_format(self.playback.format)

    def to_policy_dict(self, identity, device_uid=1002, device_gid=1003, outputs=None, capabilities=None,
                       layout=None):
        """Valid device policy version 2 for one actual device.

        identity: vendor, product, alsa_card and pcm of the device, plus its serial or an
        explicit binding. Fields the profile fixes may be omitted; supplied ones win.
        capabilities: overrides for the profile's channels, format or samplerate.
        layout: the speaker layout; required with four outputs (POLICY_LAYOUTS).
        The result always passes validate_policy_v2; anything else raises ValueError.
        """
        if not isinstance(identity, dict) or set(identity) - set(IDENTITY_KEYS):
            raise ValueError('identity: object with only ' + ', '.join(IDENTITY_KEYS) + ' required')
        found = {key: getattr(self.match, key, None) for key in IDENTITY_KEYS}
        found.update({key: item for key, item in identity.items() if item is not None})
        found = {key: item for key, item in found.items()
                 if item is not None or key not in ('serial', 'binding')}
        return validate_policy_v2({
            'version': 2, 'identity': found,
            'capabilities': {'channels': self.playback.channels, 'format': self.playback.format,
                             'samplerate': self.playback.rate, **(capabilities or {})},
            'device_uid': device_uid, 'device_gid': device_gid,
            'outputs': list(self.outputs if outputs is None else outputs),
            **({} if layout is None else {'layout': layout})})


_REQUIRED = {HardwareProfile: {'schema', 'id', 'name', 'status', 'match', 'playback', 'outputs'},
             Match: set(), Playback: {'channels', 'format', 'rate'}}


def _section(cls, value, label):
    if not isinstance(value, dict):
        raise ValueError(f'{label}: JSON object required')
    unknown = sorted(set(value) - {field.name for field in fields(cls)})
    missing = sorted(_REQUIRED[cls] - set(value))
    if unknown or missing:
        raise ValueError(f'{label}: ' + '; '.join(
            text + ', '.join(keys) for text, keys in (('unknown keys ', unknown),
                                                      ('missing keys ', missing)) if keys))
    return value


def builtin_directory():
    """The shipped profiles: the source checkout first, then an installed wheel's data files."""
    here = Path(__file__).resolve()
    candidates = [here.parents[1]/'config/hardware-profiles']
    # sys.prefix covers virtual environments; walking up from this file covers
    # --user and --prefix installs, whose data files live beside lib/.
    candidates += [root/'share/garage-audio/hardware-profiles'
                   for root in (Path(sys.prefix), *here.parents[1:])]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError('built-in hardware profiles not found; looked in '
                            + ', '.join(dict.fromkeys(map(str, candidates))))


def _read(path):
    path = Path(path)
    try:
        with path.open('rb') as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError(f'larger than {MAX_BYTES} bytes')
        return HardwareProfile.from_dict(strict_json(data.decode('utf-8')))
    except ValueError as error:  # includes JSONDecodeError and UnicodeDecodeError
        raise ValueError(f'hardware profile {path}: {error}') from None


def _sources(extra_dirs):
    """Profiles with the user's directories first, so they win equally specific matches."""
    if extra_dirs is None:
        extra_dirs = ()
    elif isinstance(extra_dirs, (str, os.PathLike)):
        extra_dirs = (extra_dirs,)
    found, origin = [], {}
    for directory in dict.fromkeys(Path(item).resolve() for item in (*extra_dirs, builtin_directory())):
        if not directory.is_dir():
            raise ValueError(f'hardware profile directory not found: {directory}')
        batch = []
        for path in directory.glob('*.json'):
            profile = _read(path)
            if profile.id in origin:
                raise ValueError(f'duplicate hardware profile id {profile.id}: '
                                 f'{origin[profile.id]} and {path}')
            origin[profile.id] = path
            batch.append(profile)
        found += sorted(batch, key=lambda profile: profile.id)
    return found


def _by_id(profiles, identifier):
    for profile in profiles:
        if profile.id == identifier:
            return profile
    raise ValueError(f'unknown hardware profile {identifier!r}; available: '
                     + ', '.join(sorted(profile.id for profile in profiles)))


def list_profiles(extra_dirs=None):
    """Every built-in and extra profile, sorted by id. One invalid file is an error."""
    return sorted(_sources(extra_dirs), key=lambda profile: profile.id)


def load_profile(path_or_id, extra_dirs=None):
    """Load by profile id, or from a file when given a Path or a string that is not a slug."""
    if isinstance(path_or_id, str) and SLUG.fullmatch(path_or_id):
        return _by_id(_sources(extra_dirs), path_or_id)
    if not isinstance(path_or_id, (str, os.PathLike)) or not str(path_or_id):
        raise ValueError('hardware profile id or path required')
    return _read(path_or_id)


def match_profile(vendor=None, product=None, alsa_card=None, pipewire_node=None, channels=None,
                  override=None, extra_dirs=None):
    """Pick the profile for a described device; an override id is exact and never falls back.

    The generic fallbacks are returned with their default channel count and format. They are
    a starting point: the caller still has to reconcile them with the real USB descriptor.
    """
    if channels is not None:
        _integer(channels, 'channels', 1, MAX_CHANNELS)
    profiles = _sources(extra_dirs)
    if override is not None:
        return _by_id(profiles, override)
    vendor, product = (value.lower() if value else None for value in (vendor, product))
    best, best_rank = None, 0
    for profile in profiles:
        if profile.status == 'generic':
            continue
        rank = profile.match.rank(vendor, product, alsa_card, pipewire_node)
        if rank > best_rank:
            best, best_rank = profile, rank
    if best is not None:
        return best
    return _by_id(profiles, GENERIC_MULTICHANNEL if channels is not None and channels > 2
                  else GENERIC_STEREO)
