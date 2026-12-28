"""Hindsight integration seam.

ALL Hindsight API calls live in this package. Nothing outside `src/hindsight/`
imports the `hindsight_client` library, so a client/server API change is a
single-package fix.
"""
