"""Pure, deterministic coaching logic: no I/O, no network, no DB, no clock reads.

Every function here takes plain values (and `now` / `today` when it needs time)
and returns plain values, so it can be unit-tested with hand-checked fixtures.
The constants are configurable defaults, not medical advice; each one's source is
recorded in docs/DECISIONS.md (D-023).
"""
