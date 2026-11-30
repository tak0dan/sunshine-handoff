#!/bin/sh
cd "$(dirname "$0")/.." && python3 -m unittest -q tests/test_handoff.py tests/test_sources.py
