"""Read JSON with comments and replace a value without rewriting its surroundings."""

import json
import re

from contracts import JsonObject
from exceptions import BusError

_STRINGS_AND_COMMENTS = re.compile(r'"(?:[^"\\]|\\.)*"|//[^\r\n]*|/\*[\s\S]*?\*/')
_STRINGS_AND_COMMAS = re.compile(r'"(?:[^"\\]|\\.)*"|,(?=\s*[}\]])')


def _clean(text: str) -> str:
    text = _STRINGS_AND_COMMENTS.sub(
        lambda match: match[0] if match[0].startswith('"') else re.sub(r"[^\r\n]", " ", match[0]),
        text,
    )
    return _STRINGS_AND_COMMAS.sub(
        lambda match: match[0] if match[0].startswith('"') else " ",
        text,
    )


def read_object(text: str) -> JsonObject:
    try:
        data = json.loads(_clean(text))
    except ValueError as error:
        raise BusError("Invalid JSONC configuration") from error
    if not isinstance(data, dict):
        raise BusError("Expected a JSONC object")
    return data


def replace_object(text: str, path: tuple[str, ...], value: JsonObject) -> str:
    cleaned = _clean(text)
    read_object(text)
    decoder = json.JSONDecoder()
    start, end = len(cleaned) - len(cleaned.lstrip()), len(cleaned.rstrip())
    for wanted in path:
        if cleaned[start] != "{":
            raise BusError("Expected a configuration object along the server path")
        index, found = start + 1, None
        while True:
            while cleaned[index].isspace():
                index += 1
            if cleaned[index] == "}":
                break
            key, index = decoder.raw_decode(cleaned, index)
            while cleaned[index].isspace():
                index += 1
            index += 1  # The colon was validated by read_object.
            while cleaned[index].isspace():
                index += 1
            value_start = index
            _, index = decoder.raw_decode(cleaned, index)
            if key == wanted:
                found = (value_start, index)
            while cleaned[index].isspace():
                index += 1
            if cleaned[index] == ",":
                index += 1
        if found is None:
            raise BusError("Native config writer did not produce the expected server entry")
        start, end = found
    replacement = json.dumps(value, ensure_ascii=False, indent=2)
    return text[:start] + replacement + text[end:]
