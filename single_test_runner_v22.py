#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
single_test_runner_v22.py

Successor to single_test_runner.py (V21). Same CLI flags, TSV schema, result
strings, and hardware behavior - see docs/V22_IMPLEMENTATION_PLAN.md for the
compatibility contract and staged migration this was built under.

V21 (single_test_runner.py) remains the trusted, rack-validated script and
is unchanged. Per CLAUDE.md section 5's migration sequence, V22 still needs
--dry-run on the correct PXE, then one explicitly-selected pilot node, then
sequential expansion, before parallel mode is trusted in production.

All actual logic lives in the v22/ package; this file is a thin entry point.
"""

from __future__ import annotations

from v22.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
