"""Map Kokoro tokens to exact original Unicode codepoint offsets."""
def align_token(text, token, cursor):
    """Keep source offsets when Misaki drops internal quotation marks.

    Its subtokenizer can turn “memory’(Author” into “memory(Author”. Only
    quotation marks and soft hyphens are optional; never guess missing words.
    """
    exact = text.find(token, cursor)
    ignored = "'‘’\u00ad"
    window_end = min(len(text), cursor + max(512, len(token) * 3))
    if exact >= 0 and not any(c in ignored for c in text[cursor:min(exact, window_end)]):
        return exact, exact + len(token)
    chars, offsets = [], []
    for i in range(cursor, window_end):
        if text[i] not in ignored:
            chars.append(text[i]); offsets.append(i)
    normalized = ''.join(c for c in token if c not in ignored)
    found = ''.join(chars).find(normalized) if normalized else -1
    if found >= 0 and (exact < 0 or offsets[found] < exact):
        return offsets[found], offsets[found + len(normalized) - 1] + 1
    if exact >= 0:
        return exact, exact + len(token)
    raise RuntimeError('Could not align a spoken token to the book text. Audio was not published.')

