"""
Shadowlab: measurement harness around the shadow-running redactor.

See ``docs/shadowlab-ontwerp.md``. This package imports from ``app`` where
useful, but ``app`` never imports from here — the dependency arrow points
one way, and the service itself is unchanged by anything in this package.
"""
