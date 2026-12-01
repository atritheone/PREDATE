"""Identify optional mod content before opening an operation's saved world."""
from pathlib import Path
import hashlib
import re
import shutil
from tempfile import TemporaryDirectory

from app_runtime import ROOT
import release
import workshop_lasers


def optional_paths(values):
    if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
        raise ValueError("Additional mods must be a list of folder paths")
    return [value for value in values if release.installed_realism_mod(value) is None]


def validate_paths(values):
    if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
        raise ValueError("Additional mods must be a list of folder paths")
    seen = set()
    for value in values:
        path = Path(value)
        if ';' in value or not path.is_absolute() or not path.is_dir() or not list(path.glob('[Aa]ddons/*.pbo')):
            raise ValueError(f"Mod folder must contain addons/*.pbo and cannot contain a semicolon: {path}")
        resolved = str(path.resolve()).casefold()
        if resolved in seen:
            raise ValueError(f"Additional mod is selected more than once: {path}")
        seen.add(resolved)


def capture(values, cache=None, expected=None, *, terrain=None):
    validate_paths(values)
    workshop = release.workshop_terrain_paths(terrain, values)[0] if terrain and terrain.workshop_id else None
    mods = []
    expected_mods = expected.get('mods', []) if expected else []
    for index, value in enumerate(values):
        base = Path(value).resolve()
        previous = expected_mods[index]['files'] if index < len(expected_mods) else {}
        mods.append(capture_mod(base, terrain if base == workshop else None, cache, previous))
    return {'schema': 1, 'mods': mods}


def capture_mod(base, terrain, cache, previous):
    files = {}
    paths = [path for folder in base.iterdir() if folder.name.casefold() in {'addons', 'keys'}
             for path in folder.rglob('*')
             if path.suffix.lower() in {'.pbo', '.bisign', '.bikey'} and path.is_file()]
    paths.extend(path for path in base.iterdir()
                 if path.name.casefold() in {'mod.cpp', 'meta.cpp'} and path.is_file())
    if terrain:
        paths.extend(terrain.workshop_mission_files(base))
    for path in sorted(paths):
        relative = path.relative_to(base).as_posix()
        if cache:
            files[relative] = cache.fingerprint(path, previous.get(relative))
            continue
        before = path.stat()
        files[relative] = release.digest(path)
        if release._file_stamp(before) != release._file_stamp(path.stat()):
            raise RuntimeError(f"Mod changed while checking it. Let its update finish, then retry: {base.name}")
    return {'path': str(base), 'files': files}


def pinned_path(item, files):
    return release.WORKSHOP_VERSIONS / release.record_fingerprint(files) / item


def pin(source, target, files, terrain, cache):
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.copy-', dir=target.parent) as temporary:
        staging = Path(temporary) / target.name
        for relative in files:
            destination = staging / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / relative, destination)
        copied = capture_mod(staging, terrain, cache, files)
        if copied['files'] != files:
            raise RuntimeError(f"Mod changed while caching it. Let the Workshop update finish and retry: {source.name}")
        try:
            staging.rename(target)
        except OSError:
            if not target.is_dir():
                raise
            # Another process published this version while we copied it.
            if capture_mod(target, terrain, cache, files)['files'] != files:
                raise ValueError(f"The local Workshop copy is damaged: {target.name}")


def verify(values, expected, cache=None, *, terrain=None):
    """Return the persistent preset and its verified local launch paths."""
    if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
        raise ValueError("Additional mods must be a list of folder paths")
    if expected is not None:
        if not isinstance(expected, dict) or expected.get('schema') != 1 or not isinstance(expected.get('mods'), list):
            raise ValueError('Unsupported operation mod record; the saved world was retained')
        if any(not isinstance(mod, dict) or not isinstance(mod.get('path'), str) or not isinstance(mod.get('files'), dict)
               for mod in expected['mods']):
            raise ValueError('Invalid operation mod record; the saved world was retained')
        if len(expected['mods']) != len(values):
            raise ValueError('This operation\'s mod preset changed. Restore its recorded preset or start a new operation.')
        for entry in expected['mods']:
            item = entry.get('workshop_id')
            if item is not None and (not isinstance(item, str) or not re.fullmatch(r'[0-9]+', item)):
                raise ValueError('Invalid operation Workshop ID; the saved world was retained')
            for name, digest in entry['files'].items():
                path = Path(name)
                if (path.anchor or not path.parts or '..' in path.parts or ':' in name or '\\' in name
                        or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)):
                    raise ValueError('Invalid operation mod file record; the saved world was retained')
    # Older hunts may have selected a Workshop copy of a now-required mod.
    # Verify its saved fingerprint against the staged copy used at launch.
    recorded, resolved = [], []
    for index, value in enumerate(values):
        if not Path(value).is_absolute() or ";" in value:
            raise ValueError("Mod folder must be an absolute path and cannot contain a semicolon.")
        staged = release.installed_realism_mod(value)
        original = Path(value).resolve()
        source = Path(staged or original).resolve()
        previous = expected['mods'][index] if expected is not None else None
        if previous is not None:
            previous_path = release.installed_realism_mod(previous['path']) or Path(previous['path'])
            if previous_path.resolve() != source:
                raise ValueError('This operation\'s mod order or folders changed. Restore its recorded preset or start a new operation.')
        files = previous['files'] if previous is not None else {}
        source_item = None if staged else release.workshop_source_id(source)
        saved_item = (previous or {}).get('workshop_id')
        if source_item and saved_item and saved_item != source_item:
            raise ValueError("This operation's mod folders changed. Restore its recorded preset.")
        item = saved_item or source_item
        target = pinned_path(item, files) if item and previous is not None else None
        location = source if source.is_dir() or target is None or not target.is_dir() else target
        if location == source and not source.is_dir() and item and previous is not None:
            raise ValueError(f"Recorded Workshop version is unavailable for {item}. Finish downloading the mod in Steam.")
        validate_paths([str(location)])
        mission_terrain = terrain if terrain and terrain.workshop_id == item else None
        current = capture_mod(location, mission_terrain, cache, {})
        if (location == source and item == workshop_lasers.ITEM_ID and target is not None and target.is_dir()
                and not workshop_lasers.matches_tested_pack(current['files'])):
            location = target
            current = capture_mod(location, mission_terrain, cache, files)
        if location != source and files != current['files']:
            raise ValueError(f"The local Workshop copy is damaged: {item}. Restore the recorded version.")
        if item:
            target = pinned_path(item, current['files'])
            if location != target:
                if target.is_dir():
                    if capture_mod(target, mission_terrain, cache, current['files'])['files'] != current['files']:
                        raise ValueError(f"The local Workshop copy is damaged: {item}. Restore the recorded version.")
                else:
                    pin(location, target, current['files'], mission_terrain, cache)
            location = target
        saved = {'path': str(source), 'files': current['files']}
        recorded.append({**saved, 'workshop_id': item} if item else saved)
        resolved.append({**current, 'path': str(location)})
    validate_paths([mod['path'] for mod in resolved])
    return {'schema': 1, 'mods': recorded}, {'schema': 1, 'mods': resolved}


def install_keys(verified, destination):
    """Add verified keys by content, preserving existing keys with reused names."""
    destination = Path(destination)
    pending = {}
    for mod in verified['mods']:
        base = Path(mod['path'])
        for relative, expected in mod['files'].items():
            if not relative.lower().endswith('.bikey'): continue
            payload = (base/relative).read_bytes()
            if hashlib.sha256(payload).hexdigest() != expected:
                raise ValueError(f'Mod signing key changed after verification: {base.name}/{relative}')
            pending[expected] = payload
    if not pending: return
    destination.mkdir(parents=True, exist_ok=True)
    existing = set()
    for key in destination.glob('*.bikey'):
        with key.open('rb') as stream:
            existing.add(hashlib.file_digest(stream, 'sha256').hexdigest())
    for digest, payload in pending.items():
        if digest in existing: continue
        target = destination/f'PredateExtra-{digest}.bikey'
        if target.exists():
            raise ValueError(f'An existing mod key copy is damaged: {target.name}')
        # Exclusive creation cannot overwrite a standard or another mod's key.
        with target.open('xb') as stream:
            stream.write(payload)
