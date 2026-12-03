# -*- coding: UTF-8 -*-
"""
Pure helpers for family authoring. No Revit or pyRevit imports, so this file
runs in plain Python as well as in pyRevit's IronPython 2.7 (no f-strings).
"""

import ntpath
import os

# Returned with every family-tool response so you can tell which code version
# Revit actually loaded (Revit caches route modules until it restarts).
TOOL_VERSION = "family-tools-4"

MM_PER_FOOT = 304.8

# Exact template file names, in order of preference (lowercase).
# Matching on the exact name matters: a substring match on
# "metric generic model" picks "Metric Generic Model Adaptive.rft" first,
# because Windows lists "Metric Generic Model Adaptive.rft" before
# "Metric Generic Model.rft". Adaptive templates are conceptual families where
# a plain extrusion is "not permitted in this type of family".
PREFERRED_TEMPLATES = ("metric generic model.rft", "generic model.rft")


def mm_to_ft(value_mm):
    """Millimetres to Revit internal units (decimal feet)."""
    return float(value_mm) / MM_PER_FOOT


def ft_to_mm(value_ft):
    """Revit internal units (decimal feet) to millimetres."""
    return float(value_ft) * MM_PER_FOOT


def collect_template_paths(roots):
    """Return every .rft file under the given folders, without duplicates.

    Folders earlier in `roots` come first, so their templates win ties.
    """
    paths = []
    seen = set()
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for filename in filenames:
                if not filename.lower().endswith(".rft"):
                    continue
                full = os.path.join(dirpath, filename)
                key = full.lower()
                if key not in seen:
                    seen.add(key)
                    paths.append(full)
    return paths


def pick_generic_model_template(paths):
    """Pick the plain Generic Model template by exact file name, or None."""
    by_name = {}
    for path in paths:
        name = ntpath.basename(path).lower()
        if name not in by_name:
            by_name[name] = path
    for wanted in PREFERRED_TEMPLATES:
        if wanted in by_name:
            return by_name[wanted]
    return None


def generic_model_candidates(paths, limit=10):
    """Templates with "generic model" in the name, to help when none matched."""
    found = [p for p in paths if "generic model" in ntpath.basename(p).lower()]
    return found[:limit]


def is_conceptual_template(path):
    """True for adaptive / mass templates, where extrusions are not allowed."""
    name = ntpath.basename(path or "").lower()
    return "adaptive" in name or "mass" in name
