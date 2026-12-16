#!/usr/bin/env python3
"""Instellingen uit EventVOX (Agent.settings) zonder Chromium: elke versie één keer, maar opnieuw als deze agent sleutels
kent die er bij het toepassen niet waren (de instelling kwam binnen terwijl een oudere versie nog draaide)."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'pi'))
import agent  # noqa: E402


def check(cond, what):
    if not cond:
        print('FOUT', what)
        sys.exit(1)
    print('ok  ', what)


class Stub:
    def __init__(self):
        self.lines = []

    def add(self, line):
        self.lines.append(line)


def fresh(state):
    a = agent.Agent.__new__(agent.Agent)
    a.state, a.log, a.saved, a.pushed = state, Stub(), 0, 0
    a.save = lambda: setattr(a, 'saved', a.saved + 1)
    a.push = lambda force=False: setattr(a, 'pushed', a.pushed + 1)
    return a


msg = json.dumps({'version': 4, 'values': {'printer_scan': True, 'nightly_hour': 5, 'volume_lock': 60}})

a = fresh({})
a.settings(msg)
check(a.state['settings'] == {'printer_scan': True, 'nightly_hour': 5}, 'alleen wat een Pi gebruikt')
check(a.state['settings_version'] == 4 and a.state['settings_keys'] == sorted(agent.SETTINGS), 'versie en bekende sleutels bewaard')
a.settings(msg)
check(a.saved == 1 and len(a.log.lines) == 1, 'dezelfde versie: niets')

# Versie 4 kwam binnen bij een oudere agent zonder printer_scan (zoals 0.0.22 tijdens het bijwerken)
old = fresh({'settings_version': 4, 'settings': {'nightly_hour': 5}, 'settings_keys': ['auto_update', 'nightly_hour', 'nightly_reload', 'update_channel']})
old.settings(msg)
check(old.state['settings'].get('printer_scan') is True, 'een sleutel die de oude versie niet kende: alsnog toegepast')
old.settings(msg)
check(old.saved == 1, 'daarna niet nog eens')

# Oude state.json zonder settings_keys: één keer opnieuw (onschuldig), daarna niet meer
legacy = fresh({'settings_version': 4, 'settings': {'nightly_hour': 5}})
legacy.settings(msg)
legacy.settings(msg)
check(legacy.saved == 1 and legacy.state['settings'].get('printer_scan') is True, 'oude state: één keer opnieuw')

# Een ongeldig bericht: niets
bad = fresh({})
bad.settings('{"values": {}}')
bad.settings('geen json')
check(bad.saved == 0 and 'settings_version' not in bad.state, 'ongeldig bericht: niets')
