"""Per-card displayed purchase interest, kept separate from sales and orders."""
import re

_NUMBER = r'(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)'
_EXACT = (
    re.compile(r'^(?:已有\s*)?(' + _NUMBER + r')\s*人\s*(?:在|正在)?\s*想拼$'),
    re.compile(r'^想拼(?:人数)?\s*[:：]?\s*(' + _NUMBER + r')\s*人$'),
)
MAX_SAFE_COUNT = 9007199254740991
INTEREST_FIELDS = ('want_pin_raw', 'want_pin_value', 'want_pin_precision', 'want_pin_unit', 'want_pin_source')


def interest_fields(original):
    """Decode only explicit card interest labels; do not estimate missing counts."""
    original = original if isinstance(original, dict) else {}
    title_lines = {line.strip() for line in str(original.get('title', '')).splitlines() if line.strip()}
    candidates = []
    for key, source in (('wantPinRaw', 'dedicated_card_interest'), ('displayTipRaw', 'card_display_tip')):
        raw = original.get(key)
        if isinstance(raw, str) and '想拼' in raw and len(raw) <= 256:
            candidates.append((raw, source))
    # Legacy raw card text can supply only a standalone label line. A title,
    # discount/promo sentence, store total or arbitrary number cannot supply it.
    for key in ('rawText', 'cardText'):
        raw = original.get(key)
        if not isinstance(raw, str) or len(raw) > 32768:
            continue
        for line in raw.splitlines():
            line = line.strip()
            if (line not in title_lines and len(line) <= 256
                    and any(pattern.fullmatch(line) for pattern in _EXACT)):
                candidates.append((line, 'card_raw_line'))
    unique = []
    for raw, source in candidates:
        if raw not in [item[0] for item in unique]:
            unique.append((raw, source))
    result = {'want_pin_raw': unique[0][0] if unique else None, 'want_pin_value': None,
              'want_pin_precision': 'missing', 'want_pin_unit': None,
              'want_pin_source': unique[0][1] if unique else None}
    if not unique:
        return result
    exact = []
    for raw, _ in unique:
        match = next((match for pattern in _EXACT if (match := pattern.fullmatch(raw.strip()))), None)
        if not match:
            result['want_pin_precision'] = 'display_not_exact'
            return result
        number = int(match.group(1).replace(',', ''))
        if number > MAX_SAFE_COUNT:
            result['want_pin_precision'] = 'display_not_exact'
            return result
        exact.append(number)
    if len(set(exact)) != 1:
        result.update(want_pin_precision='conflicting_display', want_pin_raw=' / '.join(raw for raw, _ in unique))
        return result
    result.update(want_pin_value=exact[0], want_pin_precision='exact_display', want_pin_unit='人')
    return result
