"""Incrementally decode a JSON record object or array without loading the file."""
from __future__ import annotations

import json


class InvalidRoot(ValueError):
    pass


def iter_json_records(handle, *, object_pairs_hook=None, parse_constant=None, chunk_size=65536):
    """Yield records, preserving JSON types, key order and caller duplicate tracking.

    Memory is bounded by a chunk plus the largest individual JSON value. The
    iterator must be exhausted: closing delimiters and trailing data are checked.
    """
    options = {"object_pairs_hook": object_pairs_hook}
    if parse_constant is not None:
        options["parse_constant"] = parse_constant
    decoder = json.JSONDecoder(**options)
    buffer, position, ended = "", 0, False

    def read_more():
        nonlocal buffer, ended
        block = handle.read(chunk_size)
        if not block:
            ended = True
        buffer += block
        return bool(block)

    def peek():
        nonlocal position, buffer
        while True:
            while position < len(buffer) and buffer[position] in " \t\r\n":
                position += 1
            if position < len(buffer):
                return buffer[position]
            if ended:
                return ""
            buffer, position = "", 0
            read_more()

    def value():
        nonlocal buffer, position
        # Drop decoded records, not the still-incomplete value being decoded.
        buffer, position = buffer[position:], 0
        while True:
            try:
                item, end = decoder.raw_decode(buffer)
            except json.JSONDecodeError as exc:
                if ended:
                    raise
                suffix = buffer[exc.pos:]
                incomplete = (exc.pos >= len(buffer) or exc.msg.startswith("Unterminated string")
                              or exc.msg.startswith("Invalid \\u")
                              or suffix in {"t", "tr", "tru", "f", "fa", "fal", "fals", "n", "nu", "nul", "-"}
                              or (exc.msg == "Expecting ',' delimiter" and suffix in {"e", "E", "e+", "E+", "e-", "E-", "."}))
                if not incomplete:
                    raise
                # Retry increasingly large incomplete values geometrically;
                # repeatedly decoding each 64 KiB prefix would be quadratic.
                target = max(chunk_size, len(buffer) * 2)
                while not ended and len(buffer) < target:
                    read_more()
                continue
            # A number can end exactly on a read boundary or in an exponent.
            # Do not accept its prefix before seeing the following delimiter.
            if isinstance(item, (int, float)) and not isinstance(item, bool):
                if not ended and (end == len(buffer) or buffer[end:] in {"e", "E", "e+", "E+", "e-", "E-", "."}):
                    if read_more():
                        continue
            position = end
            return item

    def finish():
        if peek():
            raise json.JSONDecodeError("Extra data", buffer, position)

    first = peek()
    if first == "[":
        position += 1
        if peek() == "]":
            position += 1
            finish()
            return
        while True:
            peek()
            yield value()
            delimiter = peek()
            if delimiter == "]":
                position += 1
                finish()
                return
            if delimiter != ",":
                raise json.JSONDecodeError("Expecting ',' delimiter", buffer, position)
            position += 1
            peek()
    else:
        record = value()
        finish()
        if not isinstance(record, dict):
            raise InvalidRoot("Top-level JSON value must be a record dictionary or a list of record dictionaries.")
        yield record
