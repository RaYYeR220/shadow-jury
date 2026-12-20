"""What releases require of each other on a deployment (stage 3, "Requirements" and
"Top-level packages").

A package requires another on a deployment when the release of the version it runs lists it;
the requirement holds when the deployment runs the required package at a version inside the
range (a package it does not run fails it). Every requirement stays inside one ecosystem.
"""
from __future__ import annotations

from typing import Any

from .versions import key

Package = tuple[str, str]
Need = tuple[Package, list[tuple]]          # (required package, range keys)


def bounds(ecosystem: str, rng: dict) -> list[tuple]:
    """A requirement's range as one (introduced, fixed) pair of keys, None for an open end."""
    return [(None if rng["introduced"] is None else key(ecosystem, rng["introduced"]),
             None if rng["fixed"] is None else key(ecosystem, rng["fixed"]))]


def compile_requires(ecosystem: str, requires: list[dict]) -> tuple[Need, ...]:
    """A release's `requires` as given, in the form the checks use."""
    return tuple(((ecosystem, r["package"]), bounds(ecosystem, r["range"])) for r in requires)


def within(version_key: Any, pair: list[tuple]) -> bool:
    low, high = pair[0]
    return (low is None or version_key >= low) and (high is None or version_key < high)


def needs_of(needs: dict, package: Package, version: str) -> tuple[Need, ...]:
    """What the release that `version` is the same version as requires (`needs` maps a
    package to {version key: requirements}); nothing for a release that requires nothing."""
    found = needs.get(package)
    if not found:
        return ()
    return found.get(key(package[0], version), ())


def holds(running: dict, required: Package, pair: list[tuple]) -> bool:
    there = running.get(required)
    return there is not None and within(key(required[0], there), pair)


def via(needs: dict, running: dict) -> dict[Package, list[str]]:
    """For each package the deployment runs, the names of the top-level packages that reach
    it by following requirements between packages it runs, in package order."""
    edges = {p: [q for q, _ in needs_of(needs, p, v) if q in running and q != p]
             for p, v in running.items()}
    required = {q for found in edges.values() for q in found}
    reached: dict[Package, set[str]] = {p: set() for p in running}
    for top in sorted(set(running) - required):
        seen, stack = set(), [top]
        while stack:
            p = stack.pop()
            if p not in seen:
                seen.add(p)
                reached[p].add(top[1])
                stack.extend(edges[p])
    return {p: sorted(names) for p, names in reached.items()}
