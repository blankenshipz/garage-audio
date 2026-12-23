#!/usr/bin/env python3
"""Owned host udhcpc hook: records lease only; never changes an active namespace address.

Operator lifecycle factory is garage_audio.audio_network.Carrier, not an HTTP helper.
"""
import ipaddress
import json
import os
from pathlib import Path
import sys
import time


def ipv4_addresses(name):
    """Valid IPv4 addresses of a space-separated udhcpc option variable, in server order."""
    found = []
    for item in os.environ.get(name, '').split():
        try:
            found.append(str(ipaddress.IPv4Address(item)))
        except ValueError:
            pass
    return found


root = Path(os.environ['GARAGE_LEASE_RECEIPT'])
value = {'event': sys.argv[1], 'received': time.monotonic()}
if sys.argv[1] in ('bound', 'renew'):
    value.update(ip=os.environ['ip'], mask=os.environ['subnet'],
        gateway=next(iter(ipv4_addresses('router')), None), seconds=int(os.environ['lease']),
        server=os.environ.get('serverid'),
        dns=ipv4_addresses('dns')[:3])  # recorded only, never applied
    if value['seconds'] <= 0:
        raise ValueError('positive DHCP lease required')
text = json.dumps(value)
with (root/'lease-events.jsonl').open('a') as history:
    history.write(text+'\n')
temporary = root/'lease.next'
temporary.write_text(text)
os.replace(temporary, root/'lease.json')
