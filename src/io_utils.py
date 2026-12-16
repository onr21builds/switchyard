"""Strict JSON at the agent, operator and browser boundaries."""

import hashlib
import json


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def decode(data: str | bytes) -> object:
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON field")
        return result

    def invalid(_):
        raise ValueError("Invalid JSON number")

    try:
        return json.loads(data, object_pairs_hook=unique, parse_constant=invalid)
    except RecursionError as error:
        raise ValueError("JSON nesting too deep") from error
