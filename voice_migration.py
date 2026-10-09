"""Reversibly change unfinished publications while the Margin service is stopped."""
import json
import shutil
from pathlib import Path


def switch_pending(data, voice, backup):
    if voice not in {'am_puck', 'am_michael', 'am_fenrir'}:
        raise ValueError('Unknown narrator')
    data, backup = Path(data), Path(backup)
    changes = []
    for path in data.glob('*/book.json'):
        book = json.loads(path.read_text())
        old = book.get('voice', 'am_michael')
        if old == voice or not book.get('publicationRequired') or (path.parent / f'narrated-{old}.epub').exists():
            continue
        annotations = book.get('highlights', [])
        sidecar = path.parent / 'highlights.json'
        if sidecar.exists():
            saved = json.loads(sidecar.read_text())
            annotations = saved.get('highlights', []) if isinstance(saved, dict) else saved
        # A not-yet-readable publication normally has no highlights. Do not
        # reinterpret old audio timestamps if legacy annotations are present.
        if annotations:
            raise ValueError(f'Unfinished book has saved highlights: {book["title"]}')
        changes.append({'id': book['id'], 'title': book['title'], 'oldVoice': old,
                        'newVoice': voice, 'book': book})
    if not changes:
        return []
    backup.mkdir(parents=True, exist_ok=False)
    names = ('book.json', 'audio-jobs.json', 'publication.json')
    for change in changes:
        target = backup / change['id']
        target.mkdir()
        for name in names:
            source = data / change['id'] / name
            if source.exists():
                shutil.copy2(source, target / name)
    report = [{k: v for k, v in change.items() if k != 'book'} for change in changes]
    (backup / 'manifest.json').write_text(json.dumps(report, indent=2))
    try:
        for change in changes:
            directory = data / change['id']
            book = {**change['book'], 'voice': voice}
            updates = {
                'audio-jobs.json': {f'{i}:{voice}': {'failures': 0} for i in range(len(book['chapters']))},
                'publication.json': {'state': 'preparing', 'percent': 0, 'format': 'epub3'},
                'book.json': book,
            }
            for name, value in updates.items():
                temp = directory / (name + '.voice-change')
                temp.write_text(json.dumps(value, ensure_ascii=False))
                temp.replace(directory / name)
    except BaseException:
        for change in changes:
            directory = data / change['id']
            for name in names:
                original = backup / change['id'] / name
                if original.exists():
                    shutil.copy2(original, directory / name)
                else:
                    (directory / name).unlink(missing_ok=True)
                (directory / (name + '.voice-change')).unlink(missing_ok=True)
        raise
    # Existing WAVs, word maps, annotations, and positions remain untouched.
    return report
