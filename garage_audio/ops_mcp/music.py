"""Music Assistant tools over the MA server JSON RPC API (command names target the MA 2.x server API)."""
import re

from .errors import OpsError
from .safety import check_ma_volume

MEDIA_TYPES = ('track', 'album', 'artist', 'playlist', 'radio')
SEARCH_KEYS = ('artists', 'albums', 'tracks', 'playlists', 'radio', 'audiobooks', 'podcasts')
MAX_TEXT, MAX_PLAYERS, MAX_GROUP, MAX_ARTISTS = 200, 256, 64, 5
MAX_IDENT, MAX_URI = 200, 1024  # ma_play_media accepts a uri of up to 1024 characters
MAX_NUMBER = 2 ** 53  # larger whole numbers are not exact in a JSON double
# C0/C1 controls, line and paragraph separators, bidi overrides and isolates, lone surrogates.
_CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]')


def text(value):
    """Display text: a string without control characters, cut to MAX_TEXT, else None."""
    return _CONTROL.sub('', value)[:MAX_TEXT] if isinstance(value, str) else None


def ident(value, limit=MAX_IDENT):
    """An identifier exactly as sent, else None: a cut or cleaned one would name something else."""
    if not isinstance(value, str) or len(value) > limit or _CONTROL.search(value):
        return None
    return value


def _uri(value):
    return ident(value, MAX_URI)


def number(value):
    """An int or float smaller in size than MAX_NUMBER, else None. NaN and Infinity fail the comparison."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if abs(value) < MAX_NUMBER else None


def flag(value):
    return value if isinstance(value, bool) else None


def _duration(value):
    value = number(value)
    return value if value is not None and value >= 0 else None


def _volume(value):
    value = number(value)
    return value if value is not None and 0 <= value <= 100 else None


def _texts(values, limit):
    """At most ``limit`` texts; entries of any other type are dropped."""
    return [text(v) for v in values if isinstance(v, str)][:limit]


def _group(value):
    """At most MAX_GROUP player ids; entries that are not valid identifiers are dropped."""
    return [v for v in value if ident(v) is not None][:MAX_GROUP] if isinstance(value, list) else None


def _album(value):
    """The album name: MA sends an object on tracks and a string in current_media."""
    return text(value.get('name') if isinstance(value, dict) else value)


# Reply key -> type check. A key in the reply stays in the result, as None if its type is wrong.
PLAYER_FIELDS = {'player_id': ident, 'display_name': text, 'name': text, 'provider': ident, 'type': text,
                 'available': flag, 'powered': flag, 'state': text, 'volume_level': _volume, 'volume_muted': flag,
                 'group_childs': _group, 'synced_to': ident, 'active_source': ident, 'active_group': ident}
MEDIA_FIELDS = {'uri': _uri, 'title': text, 'name': text, 'artist': text, 'album': _album, 'duration': _duration,
                'media_type': text}
QUEUE_FIELDS = {'queue_id': ident, 'display_name': text, 'state': text, 'shuffle_enabled': flag, 'repeat_mode': text,
                'current_index': number, 'items': number}


def _project(value, fields):
    return {k: check(value[k]) for k, check in fields.items() if k in value}


def _media(value):
    if not isinstance(value, dict):
        return None
    out = _project(value, MEDIA_FIELDS)
    artists = value.get('artists')
    if isinstance(artists, list):
        out['artists'] = _texts((a.get('name') for a in artists if isinstance(a, dict)), MAX_ARTISTS)
    return out


def _player(value, allowed):
    out = _project(value, PLAYER_FIELDS)
    if 'current_media' in value:
        out['current_media'] = _media(value.get('current_media'))
    out['controllable'] = not allowed or value.get('player_id') in allowed
    return out


def _require_player(ctx, player_id, label='player_id'):
    allowed = ctx.config.ma_players
    if allowed and player_id not in allowed:
        raise OpsError('player_not_allowed', f'{label} is not in music_assistant.players', allowed=allowed)
    return player_id


def players(ctx, _args):
    value = ctx.clients.ma.call('players/all')
    if not isinstance(value, list):
        raise OpsError('ma_error', 'unexpected players response')
    return {'players': [_player(p, ctx.config.ma_players) for p in value if isinstance(p, dict)][:MAX_PLAYERS]}


def queue(ctx, args):
    player_id, limit = args['player_id'], args.get('limit', 20)
    queues = ctx.clients.ma.call('player_queues/all')
    match = None
    for item in queues if isinstance(queues, list) else []:
        if isinstance(item, dict) and player_id in (item.get('queue_id'), item.get('player_id')):
            match = item
            break
    # The caller's player_id goes upstream as given, but is cleaned like any other text in the result.
    own_id = ident((match or {}).get('queue_id'))
    queue_id, shown_id = own_id or player_id, own_id or text(player_id)
    items = ctx.clients.ma.call('player_queues/items', {'queue_id': queue_id, 'limit': limit,
                                                        'offset': args.get('offset', 0)})
    projected = []
    for entry in items if isinstance(items, list) else []:
        if isinstance(entry, dict):
            projected.append({'queue_item_id': ident(entry.get('queue_item_id')), 'name': text(entry.get('name')),
                              'duration': _duration(entry.get('duration')), 'media': _media(entry.get('media_item'))})
    head = {}
    if match:
        head = _project(match, QUEUE_FIELDS) | {'queue_id': shown_id}
        head['current_item'] = _media((match.get('current_item') or {}).get('media_item')) if isinstance(
            match.get('current_item'), dict) else None
    return {'queue': head or {'queue_id': shown_id}, 'items': projected[:limit]}


def search(ctx, args):
    limit = args.get('limit', 10)
    types = args.get('media_types') or ['track', 'album', 'artist', 'playlist']
    value = ctx.clients.ma.call('music/search', {'search_query': args['query'], 'media_types': types,
                                                 'limit': limit,
                                                 'library_only': args.get('library_only', False)})
    results = {}
    if isinstance(value, dict):
        for key in SEARCH_KEYS:
            items = value.get(key)
            if isinstance(items, list):
                results[key] = [_media(i) | {'item_id': ident(i.get('item_id')), 'provider': ident(i.get('provider'))}
                                for i in items[:limit] if isinstance(i, dict)]
    return {'query': args['query'], 'results': results}


def play_media(ctx, args):
    player_id = _require_player(ctx, args['player_id'])
    uri = args['uri']
    option = args.get('option', 'play')
    ctx.clients.ma.call('player_queues/play_media', {'queue_id': player_id, 'media': [uri], 'option': option,
                                                     'radio_mode': args.get('radio_mode', False)})
    return {'ok': True, 'player_id': player_id, 'uri': uri, 'option': option}


TRANSPORT = {'play': 'players/cmd/play', 'pause': 'players/cmd/pause', 'stop': 'players/cmd/stop',
             'next': 'players/cmd/next', 'previous': 'players/cmd/previous'}


def transport(ctx, args):
    player_id = _require_player(ctx, args['player_id'])
    command = args['command']
    ctx.clients.ma.call(TRANSPORT[command], {'player_id': player_id})
    return {'ok': True, 'player_id': player_id, 'command': command}


def set_volume(ctx, args):
    player_id = _require_player(ctx, args['player_id'])
    level = check_ma_volume(ctx.config.policy, args['level'])
    ctx.clients.ma.call('players/cmd/volume_set', {'player_id': player_id, 'volume_level': level})
    return {'ok': True, 'player_id': player_id, 'volume_level': level,
            'ceiling': ctx.config.policy.ma_volume_max}


def set_mute(ctx, args):
    player_id = _require_player(ctx, args['player_id'])
    ctx.clients.ma.call('players/cmd/volume_mute', {'player_id': player_id, 'muted': args['muted']})
    return {'ok': True, 'player_id': player_id, 'muted': args['muted']}


def group(ctx, args):
    target = _require_player(ctx, args['target_player_id'], 'target_player_id')
    members = [_require_player(ctx, p, 'member_player_ids') for p in args['member_player_ids']]
    if target in members:
        raise OpsError('invalid_argument', 'target_player_id must not be listed as a member')
    ctx.clients.ma.call('players/cmd/group_many', {'target_player': target, 'child_player_ids': members})
    return {'ok': True, 'target_player_id': target, 'member_player_ids': members}


def ungroup(ctx, args):
    player_id = _require_player(ctx, args['player_id'])
    ctx.clients.ma.call('players/cmd/ungroup', {'player_id': player_id})
    return {'ok': True, 'player_id': player_id}
