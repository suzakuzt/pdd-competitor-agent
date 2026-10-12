"""Optional faster JSON for newly generated dashboard snapshots only.

Never use this encoder for sealed capture evidence, stored snapshot hashes, or
other byte-stable source documents. Its JSON values match the strict stdlib
contract, but valid float spellings can differ between encoders.
"""
from __future__ import annotations

import json
import math

try:
    import orjson as _orjson
except (ImportError, OSError):
    _orjson = None


def _fast_compatible(value):
    """Reject nonfinite numbers and opt out of extended/unsupported types.

    Only exact native types reach orjson: its extra datetime/dataclass/UUID
    conversions would otherwise broaden the existing dashboard JSON contract.
    Track active containers so a cycle cannot make the precheck loop forever.
    """
    compatible = True
    active = set()
    checked = set()
    stack = [(value, False)]
    while stack:
        current, leaving = stack.pop()
        kind = type(current)
        if kind in (dict, list, tuple):
            identity = id(current)
            if leaving:
                active.remove(identity)
                checked.add(identity)
                continue
            if identity in active:
                raise ValueError('Circular reference detected')
            if identity in checked:
                continue
            active.add(identity)
            stack.append((current, True))
            if kind is dict:
                for key, item in current.items():
                    if type(key) is not str:
                        compatible = False
                        if isinstance(key, float) and not math.isfinite(key):
                            raise ValueError('Out of range float values are not JSON compliant')
                    stack.append((item, False))
            else:
                stack.extend((item, False) for item in current)
        elif kind is float:
            if not math.isfinite(current):
                raise ValueError('Out of range float values are not JSON compliant')
        elif kind is int:
            if current < -(1 << 63) or current > (1 << 64) - 1:
                compatible = False
        elif kind not in (str, bool, type(None)):
            # The stdlib decides how subclasses and non-native objects behave;
            # do not let orjson silently serialize a type it uniquely supports.
            compatible = False
    return compatible


def dumps_bytes(value, *, compact=False):
    """Encode a new dashboard value: UTF-8, strict numbers, final newline.

    Missing optional wheels and values outside the native fast path retain the
    standard library's behavior, including arbitrary-size integers and errors.
    Compact publication removes whitespace only; the default indented format
    remains unchanged for existing callers and standalone exports.
    """
    if type(compact) is not bool:
        raise TypeError('compact must be a boolean')
    if _orjson is not None and _fast_compatible(value):
        try:
            option = _orjson.OPT_APPEND_NEWLINE
            if not compact:
                option |= _orjson.OPT_INDENT_2
            return _orjson.dumps(value, option=option)
        except TypeError:
            # E.g. nesting beyond orjson's limit. Never coerce values or replace
            # numbers with null; the original strict encoder is the fallback.
            pass
    options = {'separators': (',', ':')} if compact else {'indent': 2}
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, **options) + '\n').encode('utf-8')


def loads_identity_bytes(content, keys):
    """Read only prior presentation identity, never reuse old reviewed rows.

    Native decoding is safe for the normal string/null identity fields. Other
    historical identity types retain the exact stdlib behavior, including wide
    integers. Values in the discarded old queries never enter the new snapshot.
    Both paths accept a UTF-8 BOM and reject nonfinite JSON numbers; source
    evidence and source snapshot decoders are deliberately unaffected.
    """
    if type(content) is not bytes:
        raise TypeError('identity content must be bytes')
    fields = tuple(keys)
    if any(type(key) is not str for key in fields):
        raise TypeError('identity field names must be strings')
    raw = content.removeprefix(b'\xef\xbb\xbf')
    if _orjson is not None:
        try:
            previous = _orjson.loads(raw)
            if not isinstance(previous, dict):
                raise ValueError('Existing dashboard snapshot must be a JSON object')
            identity = {key: previous[key] for key in fields if key in previous}
            if all(type(value) in (str, type(None)) for value in identity.values()):
                return identity
        except ValueError:
            # A valid historical number outside the native range or an escaped
            # surrogate may still be accepted by the old decoder. Never replace
            # such values with rounded numbers or silently alter identity.
            pass

    def reject_constant(value):
        raise ValueError('Out of range float values are not JSON compliant')

    previous = json.loads(raw.decode('utf-8'), parse_constant=reject_constant)
    # json.loads('1e400') yields inf without invoking parse_constant.
    _fast_compatible(previous)
    if not isinstance(previous, dict):
        raise ValueError('Existing dashboard snapshot must be a JSON object')
    return {key: previous[key] for key in fields if key in previous}
