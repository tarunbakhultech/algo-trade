"""Tiny file store for state, trade journal and equity curve.

Layout (one folder per market so parallel jobs never touch the same file):
    <data>/<market>/state.json     cash, open positions, today's counters
    <data>/<market>/trades.jsonl   one closed trade per line, with features
    <data>/<market>/equity.jsonl   one equity point per tick
    <data>/<market>/params.json    learned parameter overrides (weekly review)
    <data>/<market>/summary.json   what the dashboard reads
In GitHub Actions <data> is a checkout of the `data` branch.
"""

from __future__ import annotations

import json
import os


class Store:
    def __init__(self, root, market):
        self.dir = os.path.join(root, market)
        os.makedirs(self.dir, exist_ok=True)

    def path(self, name):
        return os.path.join(self.dir, name)

    def read_json(self, name, default=None):
        try:
            with open(self.path(name)) as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return default

    def write_json(self, name, obj):
        tmp = self.path(name) + ".tmp"
        with open(tmp, "w") as f:
            json.dump(obj, f, indent=1, sort_keys=True, default=str)
        os.replace(tmp, self.path(name))

    def append(self, name, obj):
        with open(self.path(name), "a") as f:
            f.write(json.dumps(obj, sort_keys=True, default=str) + "\n")

    def read_lines(self, name):
        out = []
        try:
            with open(self.path(name)) as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            out.append(json.loads(line))
                        except json.JSONDecodeError:
                            pass
        except FileNotFoundError:
            pass
        return out
