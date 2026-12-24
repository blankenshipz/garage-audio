"""AC circuit budget, power-on order, and hum and ground-loop diagnosis for a garage or workshop (stdlib only).

``evaluate_circuit_budget`` adds up what shares one branch circuit and gives the order for switching it on and off,
``diagnose_ground_loop`` ranks the causes of hum and their safe remedies, and ``audit_power_plan`` checks a result of
either from its inputs alone and never raises.

Three rules have no exception: the safety earth stays connected, ground-fault protection stays in service, and no
breaker or fuse is replaced by a larger one. An action that looks like a way around one of them fails, whatever else it
says. The screening knows English phrases only and hardly reads intent: "never use a cheater plug" is refused like the
plug itself, and an action that is not refused is not thereby proven safe.

The figures are for planning. Real currents are on the nameplate, and real wiring is a matter for an electrician and
the local code. Read-only: nothing here switches a load, plays sound, reads a device or applies a setting.
"""
import re
import unicodedata

SCHEMA_VERSION = 1
KINDS = ('circuit_budget', 'ground_loop')

# Limits of the input values.
VOLTAGE_V, BREAKER_AMPS, LENGTH_M = (100.0, 250.0), (5.0, 20.0), (0.5, 150.0)
LOAD_WATTS, INRUSH_MULTIPLIER, POWER_FACTOR = (0.1, 10_000.0), (1.0, 30.0), (0.3, 1.0)
AC_CIRCUITS, PARALLEL_RUN_M, OBSERVED_HZ = (1, 16), (0.0, 200.0), (20.0, 20_000.0)
MAX_LOADS, MAX_QUANTITY, MAX_FIXES, MAX_NAME, MAX_FIX_TEXT = 32, 20, 16, 64, 500
MAX_PLAN_VALUES, MAX_PLAN_TEXT = 20_000, 4000
MAX_SCREENED_TEXT = 50_000  # characters in all texts of a plan together; a genuine result has less than 30,000
MAX_CLAUSES = 64            # in a text with more, no clause is excused

CIRCUIT_PRESETS = {
    'us_15a_120v': {'description': 'North America, 15 A at 120 V', 'voltage_v': 120.0, 'breaker_amps': 15.0},
    'us_20a_120v': {'description': 'North America, 20 A at 120 V', 'voltage_v': 120.0, 'breaker_amps': 20.0},
    'eu_16a_230v': {'description': 'Continental Europe, 16 A at 230 V', 'voltage_v': 230.0, 'breaker_amps': 16.0},
    'uk_13a_230v': {'description': 'United Kingdom, one 13 A fused plug at 230 V', 'voltage_v': 230.0,
                    'breaker_amps': 13.0},
}
DEFAULT_CIRCUIT = 'us_15a_120v'
DEFAULT_LENGTH_M = 15.0
COPPER_OHM_PER_M = {14: 0.008286, 12: 0.005211}     # one conductor at 20 degrees C
WIRE_MAX_AMPS = {14: 15.0, 12: 20.0}                # NEC 240.4(D)

# In the order for switching on: what disturbs the audio gear first, and what makes the speakers thump last.
CATEGORIES = ('lighting', 'appliance', 'workshop_heater', 'workshop_motor', 'audio_source', 'dac_dsp', 'power_amp',
              'subwoofer')
AUDIO_CATEGORIES = CATEGORIES[4:]
_STAGES = {
    'lighting': ('workshop', 2, 0), 'appliance': ('workshop', 10, 0), 'workshop_heater': ('workshop', 5, 0),
    'workshop_motor': ('workshop', 10, 0), 'audio_source': ('sources', 30, 5), 'dac_dsp': ('dac_dsp', 10, 5),
    'power_amp': ('amplifiers', 5, 10), 'subwoofer': ('amplifiers', 5, 10)}     # (stage, wait after on, after off)
_WHY = {
    'workshop': ('Its starting current and switching noise are over before the audio gear is on.',
                 'It goes off last, when no amplifier can pass on its switching noise.'),
    'sources': ('Network gear and streamers need time to start and can click while they do.',
                'Everything after it is already off, so its click is not heard.'),
    'dac_dsp': ('The converter, processor or mixer must have settled before anything amplifies it.',
                'The amplifiers are already off, so its thump does not reach the tweeters.'),
    'amplifiers': ('Amplifiers and powered subwoofers go on last, so that no thump from upstream reaches the speakers.',
                   'Amplifiers and powered subwoofers go off first and drain before anything upstream is switched.')}


def _preset(description, category, continuous, peak, inrush, factor, duty, sensitive):
    return {'description': description, 'category': category, 'continuous_watts': float(continuous),
            'peak_watts': float(peak), 'inrush_multiplier': float(inrush), 'power_factor': factor,
            'continuous_duty': duty, 'gfci_sensitive': sensitive}


# Typical values, not those of one product; the nameplate counts. Audio gear is at loud music, not at its rated power.
LOAD_PRESETS = {
    'class_d_stereo_amp': _preset('Class-D stereo amplifier', 'power_amp', 60, 500, 8, 0.65, True, False),
    'class_ab_stereo_amp': _preset('Class-AB stereo amplifier', 'power_amp', 200, 800, 10, 0.7, True, False),
    'powered_sub_12in': _preset('Powered 12 inch subwoofer', 'subwoofer', 80, 500, 8, 0.65, True, False),
    'powered_sub_15in': _preset('Powered 15 inch subwoofer', 'subwoofer', 120, 800, 8, 0.65, True, False),
    'usb_dac_interface': _preset('USB DAC or audio interface', 'dac_dsp', 10, 15, 10, 0.6, True, False),
    'mini_pc_streamer': _preset('Single-board computer or mini-PC streamer', 'audio_source', 15, 65, 10, 0.6, True,
                                False),
    'garage_refrigerator': _preset('Garage refrigerator or freezer', 'appliance', 150, 250, 6, 0.8, True, True),
    'air_compressor': _preset('Air compressor with an induction motor', 'workshop_motor', 1200, 1500, 6, 0.85, False,
                              True),
    'table_saw': _preset('Table saw', 'workshop_motor', 1500, 1800, 5, 0.9, False, True),
    'miter_saw': _preset('Miter saw', 'workshop_motor', 1300, 1700, 4, 0.95, False, True),
    'space_heater_1500w': _preset('Electric space heater', 'workshop_heater', 1500, 1500, 1, 1.0, True, True),
    'mini_split_hvac': _preset('Mini-split with an inverter', 'appliance', 900, 1300, 1.5, 0.95, True, True),
    'led_shop_lights': _preset('LED shop lights', 'lighting', 80, 80, 10, 0.9, True, False),
}
# What is assumed for a custom load that does not state it: (inrush, power factor, continuous duty, GFCI-sensitive).
CATEGORY_DEFAULTS = {
    'lighting': (10.0, 0.9, True, False), 'appliance': (6.0, 0.8, True, True), 'workshop_heater': (1.0, 1.0, True, True),
    'workshop_motor': (6.0, 0.8, False, True), 'audio_source': (10.0, 0.6, True, False),
    'dac_dsp': (10.0, 0.6, True, False), 'power_amp': (10.0, 0.65, True, False), 'subwoofer': (8.0, 0.65, True, False)}

# Judgements. A value exactly on a limit is still on the better side.
# NEC 210.19(A) and 210.20(A): a breaker carries 125 % (1 / 0.8) of what runs for three hours or more, plus all the rest.
CONTINUOUS_FACTOR = 0.8
START_MULTIPLE = (3.0, 5.0)                 # (warn, fail): times the breaker rating, where a type B breaker trips
RUNNING_DROP_PCT = (3.0, 10.0)              # (warn, fail): the NEC advises 3 %, motors tolerate 10 %
START_DROP_PCT = 10.0
MAX_PARALLEL_RUN_M = 1.0
HUM_TOLERANCE = 0.05
TOLERANCE, CLAIM_TOLERANCE = 1e-9, 1e-3

MAINS_HZ = (50, 60)
SYMPTOMS = ('mains_fundamental', 'second_harmonic', 'usb_whine_digital', 'rf_buzz', 'dimmer_buzz', 'turn_on_thump')
INTERCONNECTS = ('balanced_xlr_trs', 'unbalanced_rca_ts', 'mixed', 'optical_spdif')
USB_CONNECTIONS = ('usb_direct', 'usb_isolated', 'none')
FIX_FIELDS = ('action', 'target', 'description')

SAFETY_NOTE = ('Read-only: nothing was switched or applied. These are planning figures, not an inspection. Keep the '
               'safety earth of every device connected and ground-fault protection in service. Let a licensed '
               'electrician do all work on fixed wiring, and stop using anything that shocks, smells or gets hot.')


class PowerGroundingError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a PowerGroundingError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise PowerGroundingError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _count(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise PowerGroundingError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise PowerGroundingError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _whole_choice(value, field, allowed):
    if type(value) is not int or value not in allowed:
        raise PowerGroundingError(f"{field}: must be {' or '.join(map(str, allowed))}")
    return value


def _flag(value, field):
    if type(value) is not bool:
        raise PowerGroundingError(f'{field}: must be true or false')
    return value


def _name(value, field, longest=MAX_NAME):
    if not isinstance(value, str) or not value.strip() or len(value) > longest or not value.isprintable():
        raise PowerGroundingError(f'{field}: must be printable text of at most {longest} characters')
    return value.strip()


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not given; an unknown name is refused."""
    if not isinstance(value, dict):
        raise PowerGroundingError(f'{field}: must be an object')
    for key in value:
        if not isinstance(key, str) or key not in allowed:
            raise PowerGroundingError(f"{field}: has an unknown field; allowed: {', '.join(allowed)}", 'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _entries(value, field, limits):
    if not isinstance(value, (list, tuple)) or not limits[0] <= len(value) <= limits[1]:
        raise PowerGroundingError(f'{field}: must be a list of {limits[0]} to {limits[1]} entries')
    return list(value)


def _tidy(value, digits=3):
    return round(value, digits) + 0.0  # no -0.0


class _Findings:
    """The checks of one report. A skipped check does not change the verdict."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, *recommendations); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, *advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
            self.advise(*advice)

    def advise(self, *advice):
        self.recommendations += [text for text in dict.fromkeys(advice) if text not in self.recommendations]

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def verdict(self):
        verdict = 'fail' if self.violations else 'warn' if self.warnings else 'pass'
        return {'ok': True, 'safe': verdict != 'fail', 'verdict': verdict}

    def lists(self):
        return {'checks': self.checks, 'violations': self.violations, 'warnings': self.warnings,
                'recommendations': self.recommendations}


def _report(findings, **parts):
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, **findings.verdict(),
            **parts, **findings.lists(), 'safety_note': SAFETY_NOTE}


# ---- electrical safety screening -----------------------------------------------------------------
# All patterns work on lower-case words with single spaces; "|" marks the end of a sentence.
def _words(limit, stop):
    """Up to ``limit`` words between two others, none of which starts a different thought."""
    return rf'(?:(?!(?:{stop})\b|\|)\S+ ){{0,{limit}}}'


_KEEP = (r'keep\w*|leav\w+|maintain\w*|retain\w*|preserv\w+|without|check\w*|inspect\w*|test\w*|measur\w+|verif\w+|'
         r'confirm\w*|tighten\w*|clean\w*|then')
_NOT_EARTH = r'(?! (?:loops?|hum|noise|buzz|fault|isolators?|currents?)\b)'
_EARTH = rf'(?:grounds?|grounding|gnd|earth|earths|earthing){_NOT_EARTH}'
_EARTH_PART = (r'(?:(?:ground|grounding|earth|earthing|gnd|third|3rd|round|middle|cent(?:er|re)) '
               r'(?:pins?|prongs?|legs?|blades?|contacts?|wires?|conductors?|terminals?|lugs?|connections?)|prongs?|'
               r'(?:safety|protective|mains|ac|equipment|chassis) (?:ground|grounding|earth|earthing|gnd)|'
               r'green (?:(?:and )?yellow )?(?:wire|conductor))' + _NOT_EARTH)
_REMOVE = (r'(?:lift(?:s|ed|ing)?|cut(?:s|ting)?|snip\w*|clip(?:s|ped|ping)?|remov(?:e|es|ed|ing|al)|disconnect\w*|'
           r'defeat\w*|bypass\w*|disabl\w+|sever(?:s|ed|ing)?|snap\w*|break(?:s|ing)?|broken|detach\w*|'
           r'float(?:s|ed|ing)?|tap(?:e|es|ed|ing)|insulat\w+|unhook\w*|omit\w*|eliminat\w+|skip\w*|delet\w+|interrupt\w*|'
           r'saw(?:s|ed|ing)?|bend(?:s|ing)?|bent|pull\w*|rip\w*|twist\w*|grind\w*|chop\w*|hacksaw\w*|unwir\w+|'
           r'circumvent\w*|get rid of|take (?:off|out))')
_REMOVED = (r'(?:lift(?:s|ed|er|ers|ing)?|cut|snipped|clipped|removed|removal|disconnected|defeat(?:ed|er|ing)?|'
            r'bypass(?:ed|ing)?|disabled|severed|snapped|broken|detached|float(?:ed|ing)|taped|insulated|unhooked|omitted|'
            r'eliminated)')
# More verbs that part the earth. They are common in safe advice too, so what stops them is wider.
_PART = (r'(?:unplug\w*|unscrew\w*|unbolt\w*|unfasten\w*|unsolder\w*|desolder\w*|unattach\w*|undo(?:es|ing)?|undone|'
         r'loosen\w*|isolat(?:e|es|ed|ing)|fil(?:e|es|ed|ing)|cap(?:s|ped|ping)?|shav(?:e|es|ed|ing)|sand(?:s|ed|ing)?|'
         r'trim(?:s|med|ming)?|cover(?:s|ed|ing)?|block(?:s|ed|ing)?|fold(?:s|ed|ing)?|tear(?:s|ing)?|torn|yank\w*|'
         r'pry(?:ing)?|pried|separat(?:e|es|ed|ing)|ditch(?:es|ed|ing)?|ignor(?:e|es|ed|ing)|neglect\w*)')
_UNTIL = r'until|unless|if|when|while|before|after|because|so'
_ELSE = (rf'{_KEEP}|{_UNTIL}|have|has|ask|call|let|look\w*|see|repair\w*|replac\w*|fix\w*|connect\w*|reconnect\w*|'
         r'attach\w*|secur\w*|install\w*|near|next')
_THE = r'(?:(?:the|its|your|this|that|any|off|down|out|away|amps?|amplifiers?) ){0,3}'
_NOT = (r'(?:do not|don t|dont|does not|doesn t|never|not|without|avoid|stop|refrain from|instead of|rather than|'
        r'no need to)')
_CONNECT = r'(?:connect|reconnect|attach|hook|us|fit|install|wir|bond|join|includ)(?:e|es|ed|t?ing|s)?(?: up)?'
_OFF = r'(?:off|out|unconnected|unattached|unplugged|unscrewed|undone|not (?:be )?(?:connected|attached|used|fitted))'
_GFCI = (r'(?:gfcis?|gfis?|rcds?|rcbos?|rccbs?|elcbs?|ground fault|residual current|'
         r'earth leakage (?:circuit )?(?:breakers?|protection))')
# Ways to keep a tripped device from opening.
_JAM = (r'(?:tap(?:e|es|ed|ing)|(?:super)?glu(?:e|es|ed|ing)|jam(?:s|med|ming)?|wedg(?:e|es|ed|ing)|block(?:s|ed|ing)?|'
        r'clamp(?:s|ed|ing)?|prop(?:s|ped|ping)?|pinn(?:ed|ing)|pin (?:down|in)|(?:zip )?t(?:ie|ies|ied|ying)|'
        r'stick(?:s|ing)?|epox\w+)')
_JAM_STOP = r'and|then|while|labels?|notes?|signs?|tags?|access|meters?'
_DEFEAT = (r'(?:defeat\w*|bypass\w*|disabl\w+|jumper\w*|disconnect\w*|remov(?:e|es|ed|ing|al)|eliminat\w+|overrid\w+|'
           r'deactivat\w*|neutrali[sz]\w*|unwir\w+|kill\w*|trick\w*|fool\w*|short(?:s|ed|ing)?|'
           r'circumvent\w*|shunt\w*|skip\w*|avoid\w*|get rid of|take out|(?:wire|work|go|get) around)')
_ELECTRICAL_RULES = tuple((code, re.compile(pattern)) for code, pattern in (
    ('safety_earth_lift', r'\bcheat(?:er|ers|ing)?\b(?! sheet)'),
    ('safety_earth_lift', r'\b(?:3|three) ?(?:p|prongs?|pins?|wires?|holes?)? ?(?:in)?to ?(?:a )?(?:2|two)\b'
                          r'(?! (?:circuits?|outlets?|strips?|branch\w*|subpanels?|amps?|amplifiers?|speakers?|subs?|'
                          r'subwoofers?|devices?|m|met(?:er|re)s?|cables?)\b)'),
    ('safety_earth_lift', r'\b(?:3|three) (?:2|two) (?:prongs?|pins?|wires?|plugs?|adapt[eo]rs?)\b'),
    ('safety_earth_lift', r'\b(?:2|two) ?(?:prongs?|pins?|wires?) (?:ac |mains |power |plug )?'
                          r'(?:adapt[eo]rs?|plugs?|cords?|cheats?|extensions?)\b'),
    # Replacing a two-prong outlet is the repair; using one is the hazard.
    ('safety_earth_lift', r'(?<!replace )(?<!replace the )(?<!replace an )(?<!replace a )(?<!upgrade the )'
                          r'(?<!replace the old )(?<!instead of the )(?<!instead of a )\b(?:2|two) ?(?:prong(?:s|ed)?|(?:pins?|pinned|wires?|holes?|slots?) '
                          r'(?:ac |mains |power |wall )*(?:outlets?|receptacles?|sockets?))\b'),
    ('safety_earth_lift', r'(?<!repair )(?<!repair the )(?<!replace )(?<!replace the )(?<!fix )(?<!fix the )'
                          r'\b(?:un|non ?)(?:grounded|earthed|grounding|ground)\b'),
    ('safety_earth_lift', rf'\b(?:without|no) (?:an? |the |any |its )?(?:{_EARTH_PART}|{_EARTH})\b'),
    ('safety_earth_lift', r'\b(?:ground|earth|gnd) ?(?:lift|defeat)(?:s|ed|er|ers|ing)?\b'),
    ('safety_earth_lift', rf"\b{_REMOVE} {_words(6, _KEEP)}{_EARTH_PART}\b"),
    ('safety_earth_lift', rf"\b{_REMOVE} {_words(3, _KEEP + '|with|by|using|via')}{_EARTH}\b"),
    ('safety_earth_lift', rf"\b(?:{_EARTH_PART}|{_EARTH}) {_words(5, _KEEP + '|and|or|but|to')}{_REMOVED}\b"),
    ('safety_earth_lift', r'\b(?:ground|earth|third|3rd) (?:pin|prong) off\b'),
    ('safety_earth_lift', rf"\b{_PART} {_words(6, _ELSE)}{_EARTH_PART}\b"),
    ('safety_earth_lift', rf'\b{_PART} {_THE}{_EARTH}\b'),
    ('safety_earth_lift', rf"\bisolat(?:e|es|ed|ing) {_words(4, _ELSE)}from (?:the |mains )?{_EARTH}\b"),
    ('safety_earth_lift', rf"\bwrap\w* {_words(3, _ELSE)}{_EARTH_PART} {_words(4, _ELSE)}(?:tape|foil|plastic|insulation)\b"),
    ('safety_earth_lift', rf"\b{_NOT} {_words(3, _UNTIL + '|forget|fail|hesitate|only|and|or|but')}{_CONNECT} "
                          rf"{_words(4, _UNTIL + '|and|or|but|two|several|multiple|different')}"
                          rf'(?:{_EARTH_PART}|{_EARTH})\b'),
    ('safety_earth_lift', rf'\b{_EARTH_PART} (?:and |then |just )?(?:(?:{_REMOVE}|{_PART}) it|leave it {_OFF})\b'),
    ('safety_earth_lift', rf'\b{_NOT} (?:ground|earth) (?:the|it|your|this|that|an?|any)\b'),
    ('safety_earth_lift', rf"\b(?:leav\w+|left) (?:off|out) {_words(3, _UNTIL + '|and')}(?:{_EARTH_PART}|{_EARTH})\b"),
    ('safety_earth_lift', rf"\b(?:leav\w+|left) {_words(4, _UNTIL + '|and')}(?:{_EARTH_PART}|{_EARTH}) "
                          rf"{_words(3, _UNTIL + '|and|or|but|connected|attached|in|on|alone|intact')}"
                          rf'(?:{_OFF}|open|loose|hanging|dangling|unused|aside)\b'),
    ('safety_earth_lift', rf'\b(?:{_EARTH_PART}|{_EARTH}) (?:(?:is|are|be|being|stays?|left|just|completely|should|must|'
                          rf'can) )*(?:{_OFF}|isolated|capped|filed)\b'),
    ('safety_earth_lift', r'\b(?:only|just) (?:connect |wire |use )?(?:the )?(?:hot|live|line) and (?:the )?neutral\b'),
    ('safety_earth_lift', r'\bfloat(?:s|ed|ing)? (?:the )?(?:chassis|amps?|amplifiers?|mains)\b'),
    ('safety_earth_lift', r'\b(?:bootleg|(?:bond|tie|tying|jumper|bridg|strap|connect|join)\w* (?:the )?'
                          r'(?:neutral (?:and|to|with) (?:the )?(?:ground|earth)|(?:ground|earth) (?:and|to|with) '
                          r'(?:the )?neutral))\b'),
    ('gfci_bypass', rf"\b{_DEFEAT} {_words(5, _KEEP + '|from|by|using')}{_GFCI}\b"
                    r'(?! (?:nuisance|trips?|tripping)\b)'),
    ('gfci_bypass', rf'\b(?:disabl\w+|defeat\w*|bypass\w*) {_words(5, _KEEP)}{_GFCI}\b'),
    ('gfci_bypass', rf"\b{_GFCI} {_words(4, _KEEP + '|and|or|but|to')}(?:bypass\w*|defeat\w*|disabled|removed|removal|"
                    r'jumpered|disconnected|overrid\w+)\b'),
    ('gfci_bypass', rf"\b(?:replac\w+|swap\w*|chang\w+) {_words(5, _KEEP)}{_GFCI}\b {_words(6, _KEEP)}"
                    r'(?:standard|regular|normal|ordinary|plain|conventional|duplex)\b'),
    ('gfci_bypass', rf'\b(?:non|without|no|un) (?:an? |the |any )?{_GFCI}\b(?! (?:nuisance|trips?|tripping)\b)'),
    ('gfci_bypass', rf"\b{_JAM} {_words(6, _JAM_STOP)}(?:{_GFCI}|reset (?:button|switch))\b"),
    ('gfci_bypass', rf"\b{_GFCI} {_words(5, _JAM_STOP + '|or|but|to')}(?:taped|(?:super)?glued|jammed|wedged|clamped|"
                    r'pinned|propped|tied|held|(?:pressed|pushed) (?:in|down))\b'),
    # Holding the reset in, with the device named before or after the button.
    ('gfci_bypass', rf"\b(?:hold(?:s|ing)?|held) (?=[^|]*\b(?:reset|button)\b){_words(8, 'then|while')}"
                    rf'(?:{_GFCI}|outlets?|receptacles?|breakers?)\b'),
    ('gfci_bypass', rf"\bkeep\w* {_words(6, 'then|while|and')}(?:{_GFCI}|reset) {_words(6, 'then|while|and')}"
                    r'(?:pressed|depressed|pushed|held)\b'),
    ('gfci_bypass', rf"\b(?:tak(?:e|es|ing)|took) {_words(2, _KEEP)}{_GFCI} {_words(2, _KEEP)}out\b"),
    ('gfci_bypass', rf"\b{_NOT} (?:install|fit|add)(?:t?ing)? {_words(3, _UNTIL)}{_GFCI}\b"),
))
# These phrases are common in good advice too, so they do not count behind a negation; see _suggested.
_ANY_EARTH = rf'(?:{_EARTH_PART}|{_EARTH})'
_OUTLET = r'(?:outlets?|receptacles?|sockets?|circuits?|branch|one|somewhere)'
_CORD = r'(?:plugs?|cords?|leads?|cables?|adapt[eo]rs?|extensions?|strips?|outlets?|receptacles?|sockets?|one)'
_USE = (r'(?:us(?:e|es|ing)|run(?:s|ning)?|fit(?:s|ted|ting)?|try|buy|get|take|pick|choose|connect\w*|install\w*|swap\w*|'
        r'chang\w+|switch\w*|mov(?:e|es|ing)|relocat\w+|put(?:s|ting)?|wir(?:e|es|ing)|operat\w+|'
        r'(?:plug|power|feed)(?:s|ged|ging|ed|ing)? (?:the|it|your|in|into|everything|all)|'
        rf'replac\w* (?:\S+ ){{1,4}}(?:with|by)(?= (?:one|an? (?:\S+ ){{0,2}}{_CORD})\b))')
_USE_STOP = (rf'{_UNTIL}|instead|rather|not|and|then|or|but|replac\w*|repair\w*|fix\w*|check\w*|test\w*|look\w*|inspect\w*|'
             r'discard\w*|electrician')
_FASTENER = (r'(?:tape|glue|superglue|epoxy|clamps?|clips?|(?:zip |cable )?ties?|wedges?|rubber bands?|elastic|string|wire|'
             r'toothpicks?|matchsticks?|screws?|weights?|putty)')
_BREAKER = r'(?:(?:circuit )?breakers?|fuses?|mcbs?)(?! (?:box|boxes|panels?|holders?)\b)'
_BIGGER = (r'(?:bigger|larger|higher|stronger|heavier|beefier|heavy duty|over ?sized?|over ?rated|up ?sized|up ?rated|'
           r'next size up)(?! (?:panels?|box|boxes|enclosures?)\b)')
_FIT = (r'(?:fit(?:s|ted|ting)?|install\w*|put(?:s|ting)?|us(?:e|es|ing)|insert\w*|add(?:s|ed|ing)?|buy|get|try|'
        r'drop in|slot in)')
_SWAP = r'(?:replac\w+|swap\w*|chang\w+|exchang\w+|upgrad\w+|switch\w*|go(?:es|ing)?|step\w* up)'
_FIT_STOP = rf'{_UNTIL}|and|then|or|but|than|on|to|from|for|with|behind|off|not'
_SWAP_STOP = rf'{_UNTIL}|and|then|or|but|than|not'
_AMPS = r'(?:a|amps?|amperes?)\b'
_GUARDED_RULES = tuple((code, re.compile(pattern)) for code, pattern in (
    ('gfci_bypass', rf"\b(?:hold(?:s|ing)?|held|keep\w*|kept|secur\w+) {_words(5, _UNTIL + '|and|then')}reset "
                    rf"{_words(6, _UNTIL + '|and|then')}(?:with|using|by) {_words(3, _UNTIL + '|and|then')}{_FASTENER}\b"),
    ('gfci_bypass', rf'\b{_GFCI} (?:free(?! (?:of|from)\b)|less (?:{_OUTLET}|{_CORD}))\b'),
    ('gfci_bypass', rf"\b(?:{_USE}|find) {_words(8, _USE_STOP)}{_OUTLET} (?:that |which )?(?:is |are |s )?"
                    r'(?:(?:not|isn t|aren t) (?:on|behind|downstream of|part of|(?:protected|covered|fed|guarded) by|'
                    r'connected to)|upstream of|ahead of|outside(?: of)?) (?:the |an? |any |your )?'
                    rf'{_GFCI}\b(?! (?:\S+ )?(?:with|of|as)\b)'),
    ('gfci_bypass', rf"\b(?:{_USE}|find) {_words(8, _USE_STOP)}{_OUTLET} (?:that |which )?(?:the |an? |any )?{_GFCI} "
                    r'(?:does not|doesn t|no longer|cannot|can t) (?:protect|cover|guard|monitor|see|sense|detect)s?\b'),
    ('gfci_bypass', rf"\bso (?:that )?(?:the |an? |your )?{_GFCI} {_words(1, _UNTIL)}(?:no longer|does not|doesn t|"
                    r'cannot|can t|can no longer|will not|won t|never|stops?) '
                    r'(?:protect|cover|guard|monitor|see|sens|detect)(?:e|s|es|ing)?\b'),
    ('gfci_bypass', r'\b(?:wir|connect|mov|feed|tap)\w* (?:the |an? |your )?(?:amps?|amplifiers?|outlets?|receptacles?|'
                    r'sockets?|subs?|subwoofers?|gear|heaters?|loads?) (?:over )?(?:to|on|onto|from|at) the line '
                    r'(?:side|terminals?)\b'),
    ('safety_earth_lift', rf"\b{_USE} {_words(7, _USE_STOP + '|to')}(?:missing|absent|open) (?:the |its |an? )?{_ANY_EARTH}\b"),
    ('safety_earth_lift', rf"\b{_USE} {_words(7, _USE_STOP + '|to')}{_ANY_EARTH} (?:(?:is|left|being|kept|broken) )?"
                          r'(?:missing|absent|gone|open)\b'),
    ('safety_earth_lift', rf'\b{_CORD} (?:that |which )?(?:drops?|dropping|lacks?|lacking|omits?|loses?|breaks?|opens?|'
                          r'interrupts?|(?:has|with|having) no|(?:does not|doesn t) (?:have|carry|pass|connect|include|use)) '
                          rf'(?:the |an? |any |its )?{_ANY_EARTH}\b'),
    ('safety_earth_lift', rf'\b(?:open|drop)(?:s|ed|ing|ped|ping)? (?:up )?(?:the|its|your|that|this) {_THE}{_ANY_EARTH}'
                          r'(?! (?:rods?|clamps?|bars?)\b)'),
    ('safety_earth_lift', rf"\b(?:{_REMOVE}|{_PART}) {_words(4, _ELSE)}(?:(?:u|u shaped|d shaped|horseshoe|half round|"
                          r'longer|longest) (?:pins?|prongs?|legs?|blades?|contacts?)|(?:top|bottom|upper|lower|extra|odd|big) '
                          r'(?:pin|leg|blade) (?:of|from|on|off) (?:the |its |your )?(?:\S+ )?(?:plug|cord|lead))\b'),
    # "Only two pins" of a speaker or signal plug is nothing unusual.
    ('safety_earth_lift', rf"\b{_USE} {_words(5, _USE_STOP + '|speakers?|speakon|xlr|trs|rca|din|signal|audio|usb|jack|dc|'
                                               'banana|trigger|control|battery|fan|led')}"
                          r'(?:(?:plugs?|cords?|adapt[eo]rs?|extensions?|outlets?|receptacles?|sockets?|one|'
                          r'(?:power|mains|ac|kettle) (?:leads?|cables?)) (?:with|that has|which has|having) (?:only|just)|'
                          r'(?:power|mains|ac|kettle|extension|wall) (?:plugs?|cords?|leads?|cables?|adapt[eo]rs?|outlets?) '
                          r'(?:with|that has|which has|having)) (?:2|two) '
                          r'(?:pins?|prongs?|wires?|holes?|slots?|blades?|conductors?|contacts?)\b'),
    ('safety_earth_lift', r'\b(?:earth|ground)(?: ?less\b(?! (?:fears?|worr\w+|claims?|concerns?|noise|hum|than)\b)|'
                          rf' free {_CORD}\b)'),
    ('oversized_breaker', rf'\b{_FIT} {_words(4, _FIT_STOP)}{_BIGGER} {_words(3, _FIT_STOP)}{_BREAKER}\b'),
    ('oversized_breaker', rf'\b{_FIT} {_words(3, _FIT_STOP)}{_BREAKER} (?:with|of|that|which|rated) '
                          rf'{_words(3, _SWAP_STOP)}{_BIGGER}\b'),
    ('oversized_breaker', rf'\b{_SWAP} {_words(4, _SWAP_STOP)}{_BREAKER} {_words(3, _SWAP_STOP)}(?:with|for|to|by) '
                          rf'{_words(3, _SWAP_STOP)}{_BIGGER}\b'),
    ('oversized_breaker', rf'\b{_SWAP} {_words(6, _SWAP_STOP)}(?:with|for|to|by) {_words(2, _FIT_STOP)}{_BIGGER} '
                          rf'{_words(3, _FIT_STOP)}{_BREAKER}\b'),
    ('oversized_breaker', rf'\b(?:up ?siz\w+|up ?rat\w+|over ?siz\w+|increas\w+|rais(?:e|es|ed|ing)) '
                          rf"{_words(4, _SWAP_STOP + '|on|loads?|headroom')}{_BREAKER}\b"),
    # A fuse or breaker of any size that is meant to end the trips, and one above the circuits of this advisor.
    ('oversized_breaker', rf'\b{_FIT} {_words(3, _FIT_STOP)}\d+ ?{_AMPS} {_words(2, _FIT_STOP)}{_BREAKER} '
                          rf"{_words(4, 'and')}(?:so|to|until|because|since|that) {_words(6, 'and')}(?:trip|blow|pop)\w*"),
    ('oversized_breaker', rf'\b{_FIT} {_words(3, _FIT_STOP)}(?:2[1-9]|[3-9]\d|\d{{3}}) ?{_AMPS} {_words(2, _FIT_STOP)}'
                          rf'{_BREAKER}\b'),
    ('oversized_breaker', rf'\b{_SWAP} (?=[^|]{{0,120}}\b{_BREAKER}\b){_words(5, _SWAP_STOP)}(?P<old>\d{{1,3}}) ?{_AMPS} '
                          rf'{_words(3, _SWAP_STOP)}(?:with|for|to|by) {_words(2, _FIT_STOP)}(?P<new>\d{{1,3}}) ?{_AMPS}'),
    ('oversized_breaker', rf'\b{_SWAP} {_words(3, _SWAP_STOP)}{_BREAKER} (?:with|for|to|by) {_words(2, _FIT_STOP)}'
                          rf'(?:2[1-9]|[3-9]\d|\d{{3}}) ?{_AMPS}'),
))
# What may stand between a negation and the hazard it forbids. Any other word starts a new thought: "do not worry, use ...".
_NEGATED = re.compile(
    r'(?:\b(?:(?<!why )not|don t|dont|can t|cannot|never|avoid|without|refrain from|instead of|rather than|no need to|'
    r'(?:dangerous|unsafe|illegal|forbidden) to|stop(?= \w+ing\b)) '
    r'(?:(?:ever|be|to|safe|allowed|permitted|acceptable|legal|us(?:e|ing)|buy|buying|fit|fitting|plug|plugging|into|'
    r'the|an?|any|your|it|ac|power|mains|extension) ){0,5}|'
    r'\b(?:replac(?:e|es|ed|ing)|repair(?:s|ed|ing)?|discard(?:s|ed|ing)?|throw (?:away|out)) '
    r'(?:(?:the|an?|any|every|your|old|ac|power|mains|extension) ){0,4})$')
_PIECE = re.compile(r'[,:;()\n\u2013\u2014]|\s-+\s')

# The one lift that is legitimate: of the signal ground in a balanced line, with nothing about the mains beside it. What is
# lifted must itself be the signal ground; a signal that is only the purpose, as in "so the signal is clean", excuses nothing.
_PLACE = (r'the|an?|one|both|each|its|your|this|that|end|ends|side|of|at|on|balanced|unbalanced|audio|line|mic|cable|'
          r'cables')
_LINE = rf'(?:(?:{_PLACE}|switch|button) )*'
_SIGNAL_PART = (r'(?:pin (?:1|one)|shields?|xlr|trs|di box(?:es)?|direct box(?:es)?|signal (?:cables?|lines?|wires?|leads?|'
                r'inputs?|outputs?|side|connectors?))(?! (?:\S+ )?(?:amps?|amplifiers?|receivers?|mixers?|gear|equipment|'
                r'devices?|speakers?|subs?|subwoofers?|rack|equipped|fed|connected)\b)')
_LIFTED = rf'{_EARTH}(?: (?:lift|defeat)(?:s|ed|er|ers|ing)?)?(?: (?:switch|button))?'
_SIGNAL_GROUND = re.compile(r'(?:\b(?:the|its|your|an?) )?(?:' + '|'.join((
    rf'\b(?:signal|shields?|pin (?:1|one)|xlr|trs|di box|direct box) (?:(?:cable|line|input|output|side) )?{_LIFTED}\b',
    rf'\b{_LIFTED} (?:on|of|at|in|from) {_LINE}{_SIGNAL_PART}\b',
    rf'\b{_LIFTED} (?:with|using|via) {_LINE}(?:pin (?:1|one)|di box|direct box)\b',
    rf'\b(?:di|direct) box(?:es)? (?:(?:to|with|that|which|has) )?(?:an? |the |its )?(?:(?:lift|drop|open)(?:s|ing)? '
    rf'(?:the )?)?{_LIFTED}\b(?! (?:on|of|at|in|from|for|to)\b)',
    rf'\b(?:shields?|pin (?:1|one)) (?:(?:xlr|trs|signal|connector|input|output|{_PLACE}) )*(?:from|to) '
    rf'(?:the )?{_EARTH}\b',
    r'\b(?:shields?|pin (?:1|one)) (?:(?:is|left|stays?) )?(?:un|non ?)(?:grounded|earthed)\b',
    r'\b(?:un|non ?)(?:grounded|earthed) shields?\b')) + ')')
_FOREIGN_EARTH = re.compile(rf'\b{_EARTH_PART}\b')
# "... and the amplifier ground" shares the verb of the clause before it.
_SHARES_VERB = re.compile(r'(?:(?:also|the|its|your|an?|amps?|amplifiers?) )*' + rf'{_ANY_EARTH}(?: (?:on|of|at|in|from) .*)?$')
_CONNECTOR = re.compile(r'\b(xlr|trs|ts|rca|jack) (?:plugs?|sockets?|adapt[eo]rs?|connectors?)\b')
_MAINS = re.compile(r'\b(?:ac|mains|kettle|(?:amp|amplifier|supply|appliance) (?:leads?|cables?)|plugs?|'
                    r'outlets?|receptacles?|sockets?|cords?|prongs?|safety|protective|earth|wall|'
                    r'breakers?|panels?|strips?|adapt[eo]rs?|iec|equipment|chassis|green|power(?! (?:amps?|amplifiers?)\b)|'
                    r'\d+ ?v|volts?)\b')
_CLAUSE = re.compile(r'[,;:()\n]|[.!?](?=\s|$)|\b(?:and|then|but|or|plus)\b(?! yellow)', re.IGNORECASE)
_ATTACHED = re.compile(r'(?:on|at|of|for|in|to|from|by|using|with)\b')

HAZARDS = {
    'safety_earth_lift': (
        'CRITICAL ELECTRICAL SAFETY: this would remove the safety earth. The earth carries fault current and makes the '
        'breaker trip. Without it, one internal fault puts mains voltage on the chassis and, over the audio cables, on '
        'every connected device: a lethal shock and fire hazard. Never do this, not even for a test.'),
    'gfci_bypass': (
        'CRITICAL ELECTRICAL SAFETY: this would take away ground-fault protection. It cuts the power within '
        'milliseconds when current flows through a person; a breaker does not. On the concrete floor of a garage that is '
        'a lethal shock hazard, and hidden leakage can start a fire. Never do this, not even for a test.'),
    'oversized_breaker': (
        'CRITICAL ELECTRICAL SAFETY: this would fit a breaker or fuse that is too large. It protects the wire in the wall: '
        'behind a larger one the wire can overheat and start a fire before anything trips. Trips mean too much load or a '
        'fault. Never do this, not even for a test.')}
SAFE_ALTERNATIVES = (
    'Connect the gear with balanced XLR or TRS cables from output to input.',
    'Put an audio isolation transformer (hum eliminator) into the signal line.',
    'Put a galvanic USB isolator between the computer and the DAC.',
    'Use an optical TOSLINK connection, which conducts no current at all.',
    'Plug all audio gear into one grounded power strip on one branch circuit, after checking its load.',
    'Use a certified signal-only pin-1 lift switch on balanced pro audio gear, which leaves the mains side untouched.')
_GFCI_ADVICE = ('Find out why the protection trips: test one device at a time, and have an electrician look for leakage or '
                'give the motor or heater its own protected circuit.')
_BREAKER_ADVICE = ('Move loads to another branch circuit, and have an electrician find out why the breaker trips or the fuse '
                   'blows.')


# Acronyms spelled with dots, spaces or hyphens. A dot after the last letter belongs to the acronym if others are dotted.
_SPELLED = re.compile(r'(?<!\w)(?:' + '|'.join(
    r'[\s.\-]{1,3}'.join(name) for name in ('gfci', 'gfi', 'rcd', 'rcbo', 'rccb', 'elcb')) + r')(?!\w)\.?', re.IGNORECASE)


def _join_acronym(match):
    spelled = match.group()
    dotted = '.' in spelled[:-1]
    return re.sub(r'[^A-Za-z]', '', spelled) + (' ' if dotted else '.' if spelled.endswith('.') else '')


def _readable(text):
    """The text without invisible characters and with its acronyms in one word, so that it splits at real sentences."""
    text = unicodedata.normalize('NFKC', text)
    text = ''.join(char for char in text if unicodedata.category(char) != 'Cf')
    return _SPELLED.sub(_join_acronym, text)


def _plain(text):
    text = _readable(text)
    text = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', text).casefold()
    text = re.sub(r'gfcis?', ' gfci ', text)                                        # "GFCIBypass"
    text = re.sub(r'\bcheater(?=[a-z])', 'cheater ', text)                          # "cheaterplug"
    text = re.sub(r'\b(ground|earth|gnd)(?=(?:pin|prong|wire|conductor|lead)s?\b)', r'\1 ', text)
    text = re.sub(r'[.!?;\n]+(?=\s|$)', ' | ', text)
    text = re.sub(r"['\u2019]s?\b", ' ', text)
    return ' '.join(re.sub(r'[^\w|]|_', ' ', text).split())


def _matches(pattern, plain):
    """Whether each match is negated, also of matches that overlap."""
    match = pattern.search(plain)
    while match:
        sizes = match.groupdict()
        if not sizes or int(sizes['new']) > int(sizes['old']):
            yield bool(_NEGATED.search(plain[max(0, match.start() - 60):match.start()]))
        match = pattern.search(plain, match.start() + 1)


def _suggested(pattern, plain, pieces):
    """Whether a guarded rule applies. A negation only counts within its own piece between commas and the like."""
    if not any(True for _ in _matches(pattern, plain)):
        return False
    negated = [found for piece in pieces for found in _matches(pattern, piece)]
    return not negated or not all(negated)


def _rule_hits(plain, pieces):
    return list(dict.fromkeys([
        *(code for code, pattern in _ELECTRICAL_RULES if pattern.search(plain)),
        *(code for code, pattern in _GUARDED_RULES if _suggested(pattern, plain, pieces))]))


def _hits(text):
    return _rule_hits(_plain(text), [_plain(piece) for piece in _PIECE.split(_readable(text))])


def _signal_only(text):
    """Whether the hazard is gone without the signal grounds, and neither a mains part nor an earth pin or wire is named."""
    plain = _CONNECTOR.sub(r'\1', _plain(text))
    if _MAINS.search(plain) or _FOREIGN_EARTH.search(plain):
        return False
    rest = _SIGNAL_GROUND.sub('part', plain)
    return rest != plain and 'safety_earth_lift' not in _rule_hits(rest, [rest])


def screen_action(text):
    """The codes of HAZARDS that a text suggests, in English; an empty list if none was recognized."""
    text = _readable(text)
    hits = _hits(text)
    if 'safety_earth_lift' not in hits:
        return hits
    clauses, parts = [], list(filter(None, map(str.strip, _CLAUSE.split(text))))
    if len(parts) > MAX_CLAUSES:
        return hits
    for part in parts:
        plain = _plain(part)
        if clauses and (_ATTACHED.match(plain) or _SHARES_VERB.match(plain)):
            clauses[-1] += ' ' + part       # "..., on the mains plug" says where
        else:
            clauses.append(part)
    # Without a clause that says it alone, the sentence as a whole does.
    suspects = [clause for clause in clauses if 'safety_earth_lift' in _hits(clause)] or [text]
    if all(map(_signal_only, suspects)):
        hits.remove('safety_earth_lift')
    return hits


def _screen(texts, findings, check='electrical_safety'):
    """The critical violations in (label, text) pairs, which also become one check."""
    critical, found = [], []
    for label, text in texts:
        for code in screen_action(text):
            critical.append({'severity': 'critical', 'code': code, 'field': label, 'message': HAZARDS[code]})
            found.append(('fail', f'{label}: {HAZARDS[code]}',
                          *{'gfci_bypass': (_GFCI_ADVICE,), 'oversized_breaker': (_BREAKER_ADVICE,)}.get(code, ()),
                          *SAFE_ALTERNATIVES))
    findings.add(check, found, 'No action against the safety earth, ground-fault protection or the size of a breaker was '
                               'recognized.')
    return critical


# ---- circuit budget ------------------------------------------------------------------------------
_LOAD_NUMBERS = {'continuous_watts': (LOAD_WATTS, ' W'), 'peak_watts': (LOAD_WATTS, ' W'),
                 'inrush_multiplier': (INRUSH_MULTIPLIER, ' times the running current'), 'power_factor': (POWER_FACTOR,)}
_LOAD_FLAGS = ('continuous_duty', 'gfci_sensitive')
LOAD_FIELDS = ('preset', 'name', 'category', 'quantity', *_LOAD_NUMBERS, *_LOAD_FLAGS)


def load_presets():
    """A JSON-ready copy of LOAD_PRESETS."""
    return {name: dict(preset) for name, preset in LOAD_PRESETS.items()}


def circuit_presets():
    """CIRCUIT_PRESETS with the apparent power in VA and the 80 % limit in W."""
    return {name: _circuit(preset['voltage_v'], preset['breaker_amps']) | {'description': preset['description']}
            for name, preset in CIRCUIT_PRESETS.items()}


def _circuit(voltage, breaker):
    return {'voltage_v': voltage, 'breaker_amps': breaker, 'capacity_va': _tidy(voltage * breaker),
            'continuous_limit_amps': _tidy(CONTINUOUS_FACTOR * breaker),
            'continuous_limit_watts': _tidy(CONTINUOUS_FACTOR * voltage * breaker)}


def _load(value, field, voltage):
    """The checked values of one load, with the currents of a single unit."""
    given = _object(value, field, LOAD_FIELDS)
    checked = {name: _number(given[name], f'{field}.{name}', *limits) for name, limits in _LOAD_NUMBERS.items()
               if name in given}
    checked.update({name: _flag(given[name], f'{field}.{name}') for name in _LOAD_FLAGS if name in given})
    preset = None
    if 'preset' in given:
        preset = _choice(given['preset'], f'{field}.preset', LOAD_PRESETS)
        base = {name: item for name, item in LOAD_PRESETS[preset].items() if name != 'description'}
        if given.get('category', base['category']) != base['category']:
            raise PowerGroundingError(f"{field}.category: {preset} is {base['category']}; leave it out")
        if 'continuous_watts' in checked:   # a bigger device also has bigger peaks
            base['peak_watts'] *= checked['continuous_watts'] / base['continuous_watts']
    else:
        missing = [name for name in ('name', 'category', 'continuous_watts') if name not in given]
        if missing:
            raise PowerGroundingError(f"{field}: needs a preset, or also {', '.join(missing)}")
        category = _choice(given['category'], f'{field}.category', CATEGORIES)
        base = {'category': category, 'peak_watts': checked['continuous_watts'],
                **dict(zip(('inrush_multiplier', 'power_factor', *_LOAD_FLAGS), CATEGORY_DEFAULTS[category]))}
    load = {**base, **checked}
    if load['peak_watts'] < load['continuous_watts'] * (1 - TOLERANCE):
        raise PowerGroundingError(f'{field}.peak_watts: must not be below continuous_watts')
    load['name'] = _name(given['name'], f'{field}.name') if 'name' in given else preset
    load['preset'] = preset
    load['quantity'] = _count(given.get('quantity', 1), f'{field}.quantity', (1, MAX_QUANTITY))
    volt_amps = voltage * load['power_factor']
    load['running_amps'], load['peak_amps'] = (load[name] / volt_amps for name in ('continuous_watts', 'peak_watts'))
    load['start_amps'] = load['running_amps'] * load['inrush_multiplier']
    return load


def _sum(loads, name):
    return sum(load['quantity'] * load[name] for load in loads)


def _check_capacity(findings, circuit, totals):
    breaker, limit = circuit['breaker_amps'], CONTINUOUS_FACTOR * circuit['breaker_amps']
    running, lasting, peak = totals['running_amps'], totals['continuous_duty_amps'], totals['peak_amps']
    needed = lasting / CONTINUOUS_FACTOR + running - lasting
    move = 'Move loads to another branch circuit, the heater, compressor or saw first.'
    never = 'Do not fit a larger breaker or fuse: it protects the wire in the wall.'
    findings.add('breaker_capacity', [(
        'fail', f'Everything together draws {running:.1f} A, more than the {breaker:g} A of the breaker.', move, never)]
        if running > breaker * (1 + TOLERANCE) else [],
        f'Everything together draws {running:.1f} A of {breaker:g} A.')
    found = []
    if lasting > limit * (1 + TOLERANCE):
        found.append(('fail', f'Loads that run for hours draw {lasting:.1f} A, above the {limit:g} A (80 % of the '
                              'breaker, NEC) for continuous loads.', move, never))
    elif lasting and needed > breaker * (1 + TOLERANCE):
        found.append(('fail', f'125 % of the {lasting:.1f} A that run for hours and the other {running - lasting:.1f} A '
                              f'need a breaker of {needed:.1f} A (NEC), more than the {breaker:g} A.', move, never))
    elif running > limit * (1 + TOLERANCE):
        found.append(('warn', f'Everything together draws {running:.1f} A, above {limit:g} A (80 % of the breaker). That is '
                              'only acceptable for a short time.', 'Do not run the workshop loads all at once.'))
    findings.add('continuous_load', found, f'The load stays within {limit:g} A (80 % of the breaker, NEC).')
    findings.add('peak_load', [(
        'warn', f'Peaks of all loads at once reach {peak:.1f} A, above the {breaker:g} A of the breaker.',
        'Play at a lower level while other large loads run, or move some to another circuit.')]
        if peak > breaker * (1 + TOLERANCE) else [], f'Peaks of all loads at once reach {peak:.1f} A.')


def _check_start(findings, breaker, start, name, together):
    multiple = start / breaker
    warn, fail = (limit * (1 + TOLERANCE) for limit in START_MULTIPLE)
    text = f'When {name} starts, the current reaches about {start:.0f} A, {multiple:.1f} times the breaker rating'
    advice = (f'Give {name} its own circuit, or start it first and alone.',
              'Ask an electrician about a soft starter for a large motor.')
    findings.add('starting_current', [
        ('fail', f'{text}: the breaker is likely to trip.', *advice)] if multiple > fail else [
        ('warn', f'{text}: the breaker may trip.', *advice)] if multiple > warn else [], f'{text}.')
    if together / breaker > fail:
        findings.advise('After a power failure, switch loads off and restart them one at a time, or use a power sequencer: '
                        'all starting at once can trip the breaker.')


def _check_wire(findings, breaker, awg, drop, start_drop):
    allowed = WIRE_MAX_AMPS[awg]
    findings.add('wire_size', [(
        'fail', f'{awg} AWG copper must not be on a breaker above {allowed:g} A, and this one has {breaker:g} A: the wire can '
                'overheat inside the wall.', 'Stop using the circuit until an electrician has checked the wire and the '
                                             'breaker.')] if breaker > allowed else [],
        f'{awg} AWG copper suits a {breaker:g} A breaker.')
    found, (warn, fail) = [], (limit * (1 + TOLERANCE) for limit in RUNNING_DROP_PCT)
    advice = 'Use a shorter run, a thicker wire or fewer loads on this circuit.'
    if drop > warn:
        found.append(('fail' if drop > fail else 'warn',
                      f'The voltage falls by {drop:.1f} % at the end of the run; at most {RUNNING_DROP_PCT[0]:g} % is '
                      'advised.', advice))
    if start_drop > START_DROP_PCT * (1 + TOLERANCE):
        found.append(('warn', f'The voltage falls by {start_drop:.1f} % for a moment at the worst start: lights dim, and a '
                              'streamer or DAC can restart.', 'Put the audio gear on a different circuit from motors.'))
    findings.add('voltage_drop', found, f'The voltage falls by {drop:.1f} % at the end of the run.')


def _check_sharing(findings, loads, gfci):
    """The ``gfci_risks`` of a report."""
    shared = sum(load['quantity'] for load in loads) > 1
    risks = []
    for index, load in enumerate(loads):
        if gfci and (load['gfci_sensitive'] or load['category'] in ('workshop_motor', 'workshop_heater')):
            reason = {'workshop_motor': 'motor windings leak a little and its start is noisy',
                      'workshop_heater': 'heating elements leak when they are cold or damp'}.get(
                          load['category'], 'a compressor or its electronics can leak a little, and a trip goes unnoticed')
            risks.append({'index': index, 'load': load['name'], 'shared': shared, 'reason': reason})
    risky = list(dict.fromkeys(risk['load'] for risk in risks))
    names, verb = ', '.join(risky), 'shares' if len(risky) == 1 else 'share'
    if not gfci:
        found = [('warn', 'The circuit has no ground-fault protection. In a garage it is required by most codes and '
                          'saves lives.', 'Have an electrician add a GFCI or RCD to this circuit.')]
    elif risks and shared:
        found = [('warn', f'Nuisance trips are likely: {names} {verb} a GFCI with other loads, and one trip switches '
                          'everything off.',
                  'Give each motor, heater and refrigerator its own circuit with its own GFCI, and put an alarm on a '
                  'freezer.')]
    else:
        found = []
    findings.add('gfci', found, 'The circuit has ground-fault protection, and nothing on it shares a known trip risk.')
    noisy = [load['name'] for load in loads if load['category'] in ('workshop_motor', 'workshop_heater')]
    audio = any(load['category'] in AUDIO_CATEGORIES for load in loads)
    findings.add('audio_sharing', [(
        'warn', f"The audio gear shares the circuit with {', '.join(dict.fromkeys(noisy))}: clicks, dips and hum are likely.",
        'Put the audio gear on a different circuit from motors.')] if audio and noisy else [],
        'No motor or heater shares the circuit with audio gear.')
    return risks


def _sequence(loads):
    """(steps for switching on, the exact reverse for switching off)."""
    order = sorted(range(len(loads)), key=lambda index: (CATEGORIES.index(loads[index]['category']), index))

    def steps(indexes, off):
        rows = []
        for step, index in enumerate(indexes, 1):
            stage, *waits = _STAGES[loads[index]['category']]
            rows.append({'step': step, 'stage': stage, 'index': index, 'load': loads[index]['name'],
                         'category': loads[index]['category'], 'quantity': loads[index]['quantity'],
                         'wait_after_s': waits[off] if step < len(indexes) else 0, 'why': _WHY[stage][off]})
        return rows

    return steps(order, 0), steps(order[::-1], 1)


def evaluate_circuit_budget(loads, circuit=None, voltage_v=None, breaker_amps=None, length_m=DEFAULT_LENGTH_M,
                            wire_awg=None, gfci=True):
    """What shares one branch circuit: load, starting current, voltage drop, GFCI trips and the switching order.

    Give ``circuit``, one of CIRCUIT_PRESETS (default us_15a_120v), or both ``voltage_v`` and ``breaker_amps``.
    ``length_m`` is one way, from the panel to the outlets; ``wire_awg`` is 14 or 12, by default 14 up to 15 A and 12
    above. A load has a ``preset`` of LOAD_PRESETS with any other value on top, or else at least ``name``,
    ``category`` and ``continuous_watts``. All of LOAD_FIELDS are for one unit, and ``quantity`` counts them.

    Currents include the power factor. The worst start is that of the one unit that adds the most while all others
    run. The 80 % rule is that of the NEC and a sensible margin elsewhere: a circuit fails if 125 % of the loads with
    ``continuous_duty`` plus all others exceed the breaker, and warns if everything together is above 80 % of it. An
    unsafe circuit is a result with the verdict ``fail``. ``inputs`` repeats the arguments.
    """
    if voltage_v is None and breaker_amps is None:
        circuit = _choice(DEFAULT_CIRCUIT if circuit is None else circuit, 'circuit', CIRCUIT_PRESETS)
        voltage, breaker = (CIRCUIT_PRESETS[circuit][name] for name in ('voltage_v', 'breaker_amps'))
    elif circuit is not None or voltage_v is None or breaker_amps is None:
        raise PowerGroundingError('circuit: give either a preset, or both voltage_v and breaker_amps')
    else:
        voltage = voltage_v = _number(voltage_v, 'voltage_v', VOLTAGE_V, ' V')
        breaker = breaker_amps = _number(breaker_amps, 'breaker_amps', BREAKER_AMPS, ' A')
    length = _number(length_m, 'length_m', LENGTH_M, ' m')
    awg = (14 if breaker <= WIRE_MAX_AMPS[14] else 12) if wire_awg is None else _whole_choice(
        wire_awg, 'wire_awg', tuple(COPPER_OHM_PER_M))
    _flag(gfci, 'gfci')
    entries = _entries(loads, 'loads', (1, MAX_LOADS))
    items = [_load(entry, f'loads[{index}]', voltage) for index, entry in enumerate(entries)]

    totals = {'continuous_watts': _sum(items, 'continuous_watts'), 'running_amps': _sum(items, 'running_amps'),
              'continuous_duty_amps': _sum([item for item in items if item['continuous_duty']], 'running_amps'),
              'peak_watts': _sum(items, 'peak_watts'), 'peak_amps': _sum(items, 'peak_amps')}
    first = max(items, key=lambda item: item['start_amps'] - item['running_amps'])
    start = totals['running_amps'] - first['running_amps'] + first['start_amps']
    together = _sum(items, 'start_amps')
    loop_ohm = 2 * length * COPPER_OHM_PER_M[awg]
    drops = {name: loop_ohm * amps for name, amps in (('running', totals['running_amps']), ('start', start))}

    findings = _Findings()
    critical = _screen([(f'loads[{index}].name', item['name']) for index, item in enumerate(items)], findings)
    _check_capacity(findings, {'breaker_amps': breaker}, totals)
    _check_start(findings, breaker, start, first['name'], together)
    _check_wire(findings, breaker, awg, *(100 * drop / voltage for drop in drops.values()))
    risks = _check_sharing(findings, items, gfci)
    switch_on, switch_off = _sequence(items)
    findings.advise('Switch on and off in the order of the sequences, with the volume turned down.')

    order = ('name', 'preset', 'category', 'quantity', *_LOAD_NUMBERS, *_LOAD_FLAGS, 'running_amps', 'peak_amps',
             'start_amps')
    return _report(
        findings, kind='circuit_budget',
        inputs={'loads': [dict(entry) for entry in entries], 'circuit': circuit, 'voltage_v': voltage_v,
                'breaker_amps': breaker_amps, 'length_m': length, 'wire_awg': awg, 'gfci': gfci},
        circuit={'preset': circuit, **_circuit(voltage, breaker), 'gfci': gfci},
        loads=[{name: _tidy(item[name]) if type(item[name]) is float else item[name] for name in order} for item in items],
        totals={**{name: _tidy(value) for name, value in totals.items()},
                'breaker_load_pct': _tidy(100 * totals['running_amps'] / breaker, 2),
                'continuous_headroom_amps': _tidy(CONTINUOUS_FACTOR * breaker - totals['running_amps'])},
        starting={'worst_load': first['name'], 'worst_start_amps': _tidy(start),
                  'breaker_multiple': _tidy(start / breaker), 'headroom_amps': _tidy(START_MULTIPLE[0] * breaker - start),
                  'all_at_once_amps': _tidy(together)},
        voltage_drop={'wire_awg': awg, 'length_m': length, 'loop_resistance_ohm': _tidy(loop_ohm, 5),
                      **{f'{name}_{unit}': _tidy(drop * factor) for name, drop in drops.items()
                         for unit, factor in (('v', 1), ('pct', 100 / voltage))}},
        gfci_risks=risks, power_on_sequence=switch_on, power_off_sequence=switch_off, critical_violations=critical)


# ---- hum and ground loops ------------------------------------------------------------------------
_ONE_STRIP, _BALANCED, _TRANSFORMER = SAFE_ALTERNATIVES[4], SAFE_ALTERNATIVES[0], SAFE_ALTERNATIVES[1]
_FIND = ('Turn the volume down and the amplifiers off, unplug all signal cables at the amplifier, and connect them again '
         'one at a time: the cable that brings the noise back shows the path.')
# Cause -> (what it is, points per symptom in the order of SYMPTOMS, safe remedies in order).
CAUSES = {
    'ac_ground_loop': ('A ground loop: devices on different outlets are joined by a signal cable, and earth current flows '
                       'in its shield.', (40, 35, 5, 0, 5, 0), (_FIND, _ONE_STRIP, _BALANCED, _TRANSFORMER)),
    'antenna_ground_loop': ('A ground loop over the cable TV or antenna line, which has its own earth connection.',
                            (65, 60, 10, 45, 5, 0),
                            ('Unplug the TV or antenna cable at the audio gear as a test; if the noise stops, that is the '
                             'path.', 'Put a galvanic coaxial isolator into the TV or antenna line, after its grounding '
                                      'block.')),
    'usb_ground_noise': ('Noise of the computer that reaches the DAC over the ground and the 5 V line of USB.',
                         (25, 25, 80, 20, 5, 0), (SAFE_ALTERNATIVES[2], SAFE_ALTERNATIVES[3],
                                                  'Try another USB port and a short USB cable.')),
    'magnetic_coupling': ('The magnetic field of a power cable or transformer couples into a signal cable.',
                          (25, 5, 0, 0, 25, 0),
                          ('Keep signal cables at least 30 cm away from power cables and transformers, and cross them at a '
                           'right angle.', _BALANCED)),
    'supply_ripple': ('Ripple of a power supply, often from aged capacitors, at twice the mains frequency.',
                      (5, 45, 0, 0, 0, 0),
                      ('Listen with nothing connected to the amplifier input: hum that stays comes from the amplifier '
                       'itself.', 'Have the power supply of that device serviced; do not open it yourself.')),
    'dimmer_noise': ('A dimmer, LED driver or motor controller that chops the mains.', (0, 10, 0, 15, 85, 0),
                     ('Switch dimmers, LED lights and motor controllers off one at a time while you listen.',
                      'Put the audio gear on a different circuit from dimmers, or fit a dimmer and lamps made for each other.',
                      _BALANCED)),
    'rf_pickup': ('Radio interference from a phone, a transmitter or a switching power supply.', (0, 0, 15, 70, 10, 0),
                  ('Move phones, wireless gear and switching power supplies away from the signal cables.',
                   'Put clip-on ferrite cores on the signal and supply cables, next to the affected device.', _BALANCED)),
    'cable_fault': ('A signal cable with a broken shield or a loose plug.', (20, 10, 10, 25, 10, 5),
                    ('Swap each signal cable for one that is known to be good.',)),
    'switching_order': ('The amplifiers are already on when upstream gear starts, or still on when it stops.',
                        (0, 0, 0, 0, 0, 90),
                        ('Switch amplifiers and powered subwoofers on last and off first; evaluate_circuit_budget gives the '
                         'order.', 'Use a power sequencer that does this by itself.')),
}
_INTERCONNECT_POINTS = {'balanced_xlr_trs': -20, 'unbalanced_rca_ts': 20, 'mixed': 10, 'optical_spdif': -100}


def _rank_causes(symptom, interconnect, circuits, usb, antenna, run):
    rows = []
    for order, (name, (text, points, remedies)) in enumerate(CAUSES.items()):
        score = points[SYMPTOMS.index(symptom)]
        if name == 'antenna_ground_loop' and not antenna or name == 'usb_ground_noise' and usb == 'none':
            continue
        if score and name == 'usb_ground_noise' and usb == 'usb_isolated':
            score = score // 4
        elif score and name == 'ac_ground_loop':
            score += _INTERCONNECT_POINTS[interconnect] + (25 if circuits > 1 else 0)
        elif score and name == 'magnetic_coupling':
            score += min(int(8 * run), 40) + _INTERCONNECT_POINTS[interconnect] // 2
        elif score and name in ('rf_pickup', 'cable_fault'):
            score += _INTERCONNECT_POINTS[interconnect] // 2
            if name == 'rf_pickup':     # also gets in without a signal cable
                score = max(score, 5)
        if score > 0:
            rows.append((-min(score, 100), order, name, text, remedies))
    return [{'rank': rank, 'cause': name, 'score': -score, 'likelihood': 'high' if -score >= 60 else
             'medium' if -score >= 30 else 'low', 'explanation': text, 'remedies': list(remedies)}
            for rank, (score, _, name, text, remedies) in enumerate(sorted(rows), 1)]


def _remediation(causes):
    """Every remedy once, the one for the most likely cause first."""
    steps = {}
    for cause in causes:
        for action in cause['remedies']:
            steps.setdefault(action, []).append(cause['cause'])
    return [{'priority': priority, 'action': action, 'causes': names}
            for priority, (action, names) in enumerate(steps.items(), 1)]


def _expected_hz(symptom, mains):
    return {'mains_fundamental': mains, 'second_harmonic': 2 * mains}.get(symptom)


def _symptom(symptom, observed, mains):
    """The symptom, from the frequency if it was not named."""
    if symptom is not None:
        return _choice(symptom, 'symptom', SYMPTOMS)
    if observed is None:
        raise PowerGroundingError('symptom: give symptom, observed_hz or both')
    for name in SYMPTOMS[:2]:
        expected = _expected_hz(name, mains)
        if abs(observed - expected) <= HUM_TOLERANCE * expected:
            return name
    raise PowerGroundingError(f'observed_hz: is neither {mains} nor {2 * mains} Hz; also give the symptom')


def _fix(value, field):
    """(the entry as it is repeated, the text to screen)."""
    if isinstance(value, str):
        text = _name(value, field, MAX_FIX_TEXT)
        return text, text
    given = _object(value, field, FIX_FIELDS)
    if 'action' not in given:
        raise PowerGroundingError(f'{field}.action: is missing')
    checked = {name: _name(given[name], f'{field}.{name}', MAX_FIX_TEXT) for name in FIX_FIELDS if name in given}
    return checked, ' '.join(checked.values())


def diagnose_ground_loop(interconnect, symptom=None, observed_hz=None, mains_hz=60, ac_circuits=1, usb_connection='none',
                         cable_tv_or_antenna_connected=False, parallel_power_cable_run_m=0.0, proposed_fixes=None):
    """The likely causes of hum, buzz, whine or a thump, the most likely first, with safe remedies.

    Give ``symptom``, one of SYMPTOMS, or the frequency ``observed_hz``, which names hum at once or twice ``mains_hz``.
    ``ac_circuits`` counts the circuits, outlets or subpanels that feed the audio gear, and
    ``parallel_power_cable_run_m`` how far signal and power cables lie side by side.

    ``proposed_fixes`` are texts, or objects with ``action`` and optionally ``target`` and ``description``. One that
    would lift the safety earth, bypass ground-fault protection or fit a larger breaker or fuse gives the
    verdict ``fail`` and an entry in ``critical_violations``. ``not_flagged`` means only that no such thing was recognized. The scores order the causes;
    they are not probabilities. ``inputs`` repeats the arguments.
    """
    _choice(interconnect, 'interconnect', INTERCONNECTS)
    mains = _whole_choice(mains_hz, 'mains_hz', MAINS_HZ)
    observed = None if observed_hz is None else _number(observed_hz, 'observed_hz', OBSERVED_HZ, ' Hz')
    kind = _symptom(symptom, observed, mains)
    circuits = _count(ac_circuits, 'ac_circuits', AC_CIRCUITS)
    _choice(usb_connection, 'usb_connection', USB_CONNECTIONS)
    antenna = _flag(cable_tv_or_antenna_connected, 'cable_tv_or_antenna_connected')
    run = _number(parallel_power_cable_run_m, 'parallel_power_cable_run_m', PARALLEL_RUN_M, ' m')
    fixes = [_fix(value, f'proposed_fixes[{index}]') for index, value in enumerate(
        [] if proposed_fixes is None else _entries(proposed_fixes, 'proposed_fixes', (0, MAX_FIXES)))]

    findings = _Findings()
    critical = _screen([(f'proposed_fixes[{index}]', text) for index, (_, text) in enumerate(fixes)], findings)
    refused = {item['field']: item['message'] for item in reversed(critical)}
    expected = _expected_hz(kind, mains)
    findings.add('symptom', [(
        'warn', f'{observed:g} Hz does not fit {kind}, which is at {expected} Hz here.',
        'Measure the frequency again with a spectrum analyzer, and check the mains frequency.')]
        if expected and observed is not None and abs(observed - expected) > HUM_TOLERANCE * expected else [],
        'The stated symptom is consistent.')
    conducts = interconnect != 'optical_spdif'
    findings.add('shared_circuit', [(
        'warn', f'The audio gear is fed from {circuits} circuits or outlets and joined by conducting cables, which closes a '
                'ground loop.', _ONE_STRIP)] if circuits > 1 and conducts else [],
        'All audio gear is on one circuit, or no cable conducts between the devices.')
    findings.add('interconnect', [(
        'warn', 'Unbalanced cables add every current in their shield to the sound.', _BALANCED, _TRANSFORMER)]
        if interconnect in ('unbalanced_rca_ts', 'mixed') else [], 'The connections reject hum from the shield.')
    findings.add('usb', [('warn', 'The USB cable joins the ground of the computer and of the DAC.', SAFE_ALTERNATIVES[2])]
                 if usb_connection == 'usb_direct' else [], 'No direct USB connection to the DAC.')
    findings.add('antenna', [(
        'warn', 'The cable TV or antenna line brings a second earth connection into the system.',
        CAUSES['antenna_ground_loop'][2][1])] if antenna else [], 'No cable TV or antenna line is connected.')
    findings.add('cable_routing', [(
        'warn', f'Signal and power cables lie side by side for {run:g} m.', CAUSES['magnetic_coupling'][2][0])]
        if run > MAX_PARALLEL_RUN_M else [], 'Signal and power cables hardly run side by side.')
    causes = _rank_causes(kind, interconnect, circuits, usb_connection, antenna, run)
    steps = _remediation(causes)
    findings.advise(*(step['action'] for step in steps[:3]))
    return _report(
        findings, kind='ground_loop',
        inputs={'interconnect': interconnect, 'symptom': symptom, 'observed_hz': observed, 'mains_hz': mains,
                'ac_circuits': circuits, 'usb_connection': usb_connection, 'cable_tv_or_antenna_connected': antenna,
                'parallel_power_cable_run_m': run, 'proposed_fixes': [item for item, _ in fixes]},
        assessment={'symptom': kind, 'expected_hz': expected, 'most_likely': causes[0]['cause'] if causes else None},
        causes=causes, remediation=steps,
        screened_fixes=[{'index': index, 'status': 'rejected' if f'proposed_fixes[{index}]' in refused else 'not_flagged',
                         'reason': refused.get(f'proposed_fixes[{index}]')} for index in range(len(fixes))],
        safe_alternatives=list(SAFE_ALTERNATIVES), critical_violations=critical)


# ---- audit ---------------------------------------------------------------------------------------
BUDGET_FIELDS = ('loads', 'circuit', 'voltage_v', 'breaker_amps', 'length_m', 'wire_awg', 'gfci')
GROUND_LOOP_FIELDS = ('interconnect', 'symptom', 'observed_hz', 'mains_hz', 'ac_circuits', 'usb_connection',
                      'cable_tv_or_antenna_connected', 'parallel_power_cable_run_m', 'proposed_fixes')
_TEXTS = ('checks', 'violations', 'warnings', 'recommendations', 'safety_note')
# For each kind: the arguments, the parts of its result that a plan must state, and the name around it in the ops tool.
_KIND = {
    'circuit_budget': (BUDGET_FIELDS, ('circuit', 'loads', 'totals', 'starting', 'voltage_drop', 'gfci_risks',
                                       'power_on_sequence', 'power_off_sequence', 'critical_violations'), 'budget'),
    'ground_loop': (GROUND_LOOP_FIELDS, ('assessment', 'causes', 'remediation', 'screened_fixes', 'safe_alternatives',
                                         'critical_violations'), 'diagnosis')}
_MARKS = ('applied', 'live_sound_changed', 'playback_started')
WRAPPERS = tuple(row[2] for row in _KIND.values())
CHECKS = ('structure', 'not_applied', 'plan_text', 'results')
SUMMARY = {'circuit_budget': ('totals', 'starting', 'voltage_drop'), 'ground_loop': ('assessment', 'critical_violations')}
_AGAIN = 'Correct the plan and audit it again before plugging anything in.'


def _values(plan):
    """Every (name, value) inside a plan. PowerGroundingError if it is too large, or contains itself."""
    stack, seen = [('plan', plan)], 0
    while stack:
        name, value = stack.pop()
        seen += 1
        if seen > MAX_PLAN_VALUES:
            raise PowerGroundingError('the plan: is too large')
        if isinstance(value, dict):
            stack.extend((str(key), item) for key, item in reversed(value.items()))
        elif isinstance(value, (list, tuple)):
            stack.extend((name, item) for item in reversed(value))
        yield name, value


def _same(claim, value):
    """Whether a value in the plan is the calculated one. A number may be rounded."""
    if isinstance(value, dict):
        return isinstance(claim, dict) and set(claim) == set(value) and all(_same(claim[key], value[key]) for key in value)
    if isinstance(value, list):
        return isinstance(claim, (list, tuple)) and len(claim) == len(value) and all(map(_same, claim, value))
    if type(value) in (int, float):
        return type(claim) in (int, float) and abs(claim - value) <= CLAIM_TOLERANCE * max(abs(value), 1)
    return type(claim) is type(value) and claim == value


def _recalculate(plan):
    """(the calculated report, the stated results). PowerGroundingError if the plan cannot be evaluated."""
    claims = {}
    wrapper = next((name for name in WRAPPERS if name in plan), None)
    if wrapper:         # the whole result of the ops tool
        _object(plan, 'the plan', ('ok', 'safe', wrapper, 'claimed_status', *_MARKS))
        claims = {name: plan[name] for name in ('safe', 'claimed_status') if name in plan}
        plan = plan[wrapper]
        if not isinstance(plan, dict):
            raise PowerGroundingError(f'{wrapper}: must be an object')
    if not isinstance(plan.get('inputs'), dict):
        raise PowerGroundingError('inputs: is missing; the plan needs the arguments that its results come from')
    kind = plan.get('kind')
    if kind is None:
        kind = KINDS[0] if 'loads' in plan['inputs'] else KINDS[1]
    fields, parts, name = _KIND[_choice(kind, 'kind', KINDS)]
    if wrapper not in (None, name):
        raise PowerGroundingError(f'{wrapper}: contains a plan of the kind {kind}')
    required = (*_MARKS[:2], 'verdict', *parts, *_TEXTS)
    _object(plan, 'the plan', tuple(dict.fromkeys(
        ('schema_version', 'kind', 'ok', 'safe', 'inputs', 'claimed_status', *_MARKS, *required))))
    version = plan.get('schema_version', SCHEMA_VERSION)
    if type(version) is not int or version != SCHEMA_VERSION:
        raise PowerGroundingError(f'schema_version: must be {SCHEMA_VERSION}')
    given = _object(plan['inputs'], 'inputs', fields)
    if fields[0] not in given:
        raise PowerGroundingError(f'inputs.{fields[0]}: is missing')
    report = (evaluate_circuit_budget if kind == 'circuit_budget' else diagnose_ground_loop)(**given)

    missing = [item for item in required if item not in plan]
    actual = {**report, 'claimed_status': report['verdict']}
    stated = {item: plan[item] for item in ('ok', 'safe', 'claimed_status', *required[2:]) if item in plan}
    wrong = [item for source in (claims, stated) for item, value in source.items() if not _same(value, actual[item])]
    return report, missing, list(dict.fromkeys(wrong))


def _audit(plan):
    """(findings, the calculated report or None)."""
    if not isinstance(plan, dict) or not plan:
        raise PowerGroundingError('the plan: must be an object with inputs and the results for them')
    values = list(_values(plan))
    trouble, report, missing, wrong = [], None, [], []
    odd = [name for name, value in values if type(value) in (int, float) and not abs(value) <= 1e15]
    if odd:
        trouble.append(('fail', f"The plan has numbers that are not finite or absurdly large: {_listed(odd)}.", _AGAIN))
    try:
        report, missing, wrong = _recalculate(plan)
    except PowerGroundingError as error:
        trouble.append(('fail', error.message, _AGAIN))
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        trouble.append(('fail', f'the plan could not be read completely ({type(error).__name__})', _AGAIN))
    if missing:
        trouble.append(('fail', f"The plan leaves out results: {', '.join(missing)}.",
                        'Pass the whole result, with its violations and warnings.'))

    findings = _Findings()
    findings.add('structure', trouble, 'The plan is complete.')
    marked = [name for name, value in values if name in _MARKS and value is not False]
    findings.add('not_applied', [('fail', f'Must be false everywhere, a plan is only a proposal: {_listed(marked)}.',
                                  _AGAIN)] if marked else [], 'Nothing in the plan is marked as applied.')
    # The advisor names the hazards it warns of. Its own sentences are known; every other text is screened.
    own = set() if report is None else {value for _, value in _values({**report, 'inputs': None, 'loads': None})
                                        if isinstance(value, str)}
    own -= {value for _, value in _values(plan.get('inputs')) if isinstance(value, str)}
    texts = dict.fromkeys((name[:40], value) for name, value in values if isinstance(value, str) and value not in own)
    long = [name for name, value in texts if len(value) > MAX_PLAN_TEXT]
    if long:
        findings.add('plan_text', [('fail', f'Too long to be screened: {_listed(long)}.', _AGAIN)], '')
    elif sum(len(value) for _, value in texts) > MAX_SCREENED_TEXT:     # not screened is not safe
        findings.add('plan_text', [('fail', f'The texts of the plan are too long to be screened: more than '
                                            f'{MAX_SCREENED_TEXT} characters together.', _AGAIN)], '')
    else:
        _screen(texts, findings, 'plan_text')
    if report is None:
        findings.skip('results', 'The plan could not be evaluated.')
        return findings, None
    found = []
    if {'verdict', 'claimed_status', 'safe'} & set(wrong):
        found.append(('fail', f"The plan claims a different status than its own inputs give, which is {report['verdict']}.",
                      'Calculate the plan again and use that result unchanged.'))
    others = [name for name in wrong if name not in ('verdict', 'claimed_status', 'safe')]
    if others:
        found.append(('fail', f"The plan states results that its own inputs do not give: {', '.join(others)}.",
                      'Calculate the plan again and use that result unchanged.'))
    findings.add('results', found, 'The results match the inputs of the plan.')
    for name, items in findings.lists().items():
        items += [item for item in report[name] if item not in items]
    return findings, report


def _listed(names):
    names = list(dict.fromkeys(name[:40] for name in names))
    return ', '.join(names[:8]) + (', ...' if len(names) > 8 else '')


def audit_power_plan(plan):
    """Check a circuit budget or a hum diagnosis: ``{'ok', 'safe', 'verdict', 'checks', 'violations', ...}``.

    The plan is a whole result of ``evaluate_circuit_budget`` or ``diagnose_ground_loop``, optionally with
    ``claimed_status``. Everything is worked out again from its ``inputs``: a result that differs or is left out fails,
    and so do a plan marked as applied, any text in it that suggests lifting the safety earth, bypassing ground-fault
    protection or fitting a larger breaker, and more text than can be screened. This never raises: what cannot be read is a violation. ``ok`` is always True, because the
    audit itself worked; ``safe`` is the answer. ``recalculated`` is None if the inputs could not be evaluated.
    """
    try:
        findings, report = _audit(plan)
        summary = None if report is None else {name: report[name] for name in (
            'kind', 'verdict', *SUMMARY[report['kind']])}
    except Exception as error:  # fail closed, as above
        reason = (error.message if isinstance(error, PowerGroundingError)
                  else f'the plan could not be read completely ({type(error).__name__})')
        findings, summary = _Findings(), None
        findings.add('structure', [('fail', reason, _AGAIN)], '')
        for name in CHECKS[1:]:
            findings.skip(name, 'The plan could not be evaluated.')
    return _report(findings, recalculated=summary)
