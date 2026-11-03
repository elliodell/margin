"""Map Kokoro tokens to exact original Unicode codepoint offsets."""
# Only quotation marks and soft hyphens are optional when aligning spoken
# tokens; missing words are never guessed. Hoisted to module level so the
# per-token hot path avoids rebuilding the filter set and filtering
# character by character (this runs once per spoken word, hundreds of
# thousands of times per book).
_IGNORED = frozenset(["'", "\u2018", "\u2019", "\u00ad"])
_IGNORED_TABLE = str.maketrans("", "", "".join(sorted(_IGNORED)))


def align_token(text, token, cursor):
    """Keep source offsets when Misaki drops internal quotation marks.

    Its subtokenizer can turn “memory’(Author” into “memory(Author”. Only
    quotation marks and soft hyphens are optional; never guess missing words.
    """
    exact = text.find(token, cursor)
    # Hoist the length: it is used for the window bound and for both
    # exact-match returns, and the token does not change while aligning.
    token_len = len(token)
    window_end = min(len(text), cursor + max(512, token_len * 3))
    # Four C-level substring scans instead of a Python-level loop over every
    # character up to the match; this runs once per spoken word.
    window = text[cursor:min(exact, window_end)] if exact >= 0 else ''
    if exact >= 0 and not any(c in window for c in _IGNORED):
        return exact, exact + token_len
    chars, offsets = [], []
    for i in range(cursor, window_end):
        if text[i] not in _IGNORED:
            chars.append(text[i]); offsets.append(i)
    normalized = token.translate(_IGNORED_TABLE)
    found = ''.join(chars).find(normalized) if normalized else -1
    if found >= 0 and (exact < 0 or offsets[found] < exact):
        return offsets[found], offsets[found + len(normalized) - 1] + 1
    if exact >= 0:
        return exact, exact + token_len
    raise RuntimeError('Could not align a spoken token to the book text. Audio was not published.')

