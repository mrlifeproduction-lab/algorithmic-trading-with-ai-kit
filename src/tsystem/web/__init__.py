"""Local web interface (always starts in paper trading; GO LIVE is a protected switch).

A small server written with the Python standard library only. It listens on this computer only
(127.0.0.1), shows the state of the system and runs a FIXED list of the scripts of the kit.
It never reads or shows the values of the .env file: only whether each key is present.
"""
