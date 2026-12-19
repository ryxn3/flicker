"""Plugin system.

Plugins are folders with a ``plugin.json`` manifest and Python code. They run in a
separate *plugin host* process (``flicker.plugins.host``), so a slow or crashing plugin
can never freeze or crash the player; the player talks to the host over a pipe.

  manifest.py  - parse and validate plugin.json
  registry.py  - find installed plugins, enabled state, plugin-provided presets/tools
  sandbox.py   - permission checks (audit hooks) inside the host
  api.py       - the ``api`` object plugins receive (runs inside the host)
  host.py      - the host process
  client.py    - the player side: starts/monitors the host, routes messages
"""
