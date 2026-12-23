"""A synthetic room for the fit and diagnostics tests. A helper, not a test; nothing here is measured."""
import math
import random

from garage_audio import measurement

RATE = 48000
GRID = [20*50**(i/240) for i in range(241)]  # 20 Hz to 1 kHz.
ROLLOFF_ORDER = 4


def bump(frequency, centre, height, width):
    """A Gaussian in log frequency; it falls to height/e at width octaves from the centre."""
    return height*math.exp(-(math.log2(frequency/centre)/width)**2)


def rolloff(frequency, corner):
    """A Butterworth high-pass, 24 dB per octave: -3 dB at the corner."""
    return -10*math.log10(1+(corner/frequency)**(2*ROLLOFF_ORDER))


def room(modes=(), nulls=(), tilt_db_per_octave=0, rolloff_hz=None, positions=3, seed=1, channel='left',
         variation=1):
    """measurement.analyze() of one synthetic response per position.

    modes and nulls hold (centre_hz, height_db, width_octaves); the height of a null is negative.
    Each position gets its own level (up to 2 dB), and each bump moves up to 1 % in frequency and
    5 % in height, all repeatable from seed. variation scales this; 0 makes all positions equal.
    """
    for _, height, _ in modes:
        if height <= 0: raise ValueError('a mode needs a positive height')
    for _, height, _ in nulls:
        if height >= 0: raise ValueError('a null needs a negative height')
    generator = random.Random(seed)

    def vary(amount):
        return variation*generator.uniform(-amount, amount)

    names = [f'p{index}' for index in range(positions)]
    files = []
    for name in names:
        level = 70+vary(2)
        bumps = [(centre*(1+vary(.01)), height*(1+vary(.05)), width) for centre, height, width in (*modes, *nulls)]
        points = [{'frequency_hz': hz,
                   'db': level + tilt_db_per_octave*math.log2(hz/GRID[0])
                   + (rolloff(hz, rolloff_hz) if rolloff_hz else 0)
                   + sum(bump(hz, *item) for item in bumps)} for hz in GRID]
        files.append({'id': name, 'sha256': name, 'format': 'rew-response', 'points': points,
                      'metadata': {'source': 'synthetic', 'channel': channel, 'position': name, 'sample_rate': RATE,
                                   'orientation': '90', 'calibration_sha256': 'a'*64, 'calibration_applied': True,
                                   'timing_reference': 'synthetic', 'timing_quality': 'unknown'}})
    return measurement.analyze({'files': files, 'plan': {
        'sample_rate': RATE, 'orientation': '90', 'channels': [channel], 'positions': names}})
