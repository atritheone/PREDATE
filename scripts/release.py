"""Release inputs and fingerprints; no downloads, saves or credentials are managed here."""
from pathlib import Path
import ctypes
import hashlib
import json
import os
import re
import subprocess
import time

from app_runtime import ROOT
import maps
STEAM = Path(r"C:\Program Files (x86)\Steam\steamapps")
WORKSHOP = STEAM / "workshop/content/221100"
CONSOLE_WORKSHOP = STEAM / "content/app_221100"
WORKSHOP_VERSIONS = ROOT / "mods/workshop-versions"
LOCK = ROOT / "config/release-lock.json"
REALISM_MODS = {"@BetterSnapSounds": "2565724570", "@ReactiveRagdolls": "3824364587"}
DEPENDENCIES = {"@CF": "1559212036", "@DabsFramework": "2545327648",
                "@ExpansionCore": "2291785308", "@ExpansionAI": "2792982069",
                **REALISM_MODS}


def workshop_addons_ready(package):
    return any(path.is_file() for path in package.glob("[Aa]ddons/*.pbo"))


def workshop_mission_ready(terrain, package):
    native = terrain.workshop_mission(package)
    required = ("cfgeconomycore.xml", "db/events.xml", "mapgrouppos.xml", "mapgroupproto.xml")
    return all((native / name).is_file() for name in required)


def workshop_terrain_paths(terrain, preferred=()):
    if not terrain.workshop_packages:
        return ()
    recorded = {Path(value).resolve() for value in preferred}
    pinned = {path.name: path for path in sorted(recorded)
              if path.is_relative_to(WORKSHOP_VERSIONS.resolve())}
    paths = []
    for item, _ in terrain.workshop_packages:
        subscribed = (WORKSHOP / item).resolve()
        console = (CONSOLE_WORKSHOP / f"item_{item}").resolve()
        options = (subscribed, console)
        selected = pinned.get(item) or next((path for path in options if path in recorded), None)
        if selected is None:
            installed = [path for path in options if workshop_addons_ready(path)]
            if item == terrain.workshop_id:
                installed = [path for path in installed if workshop_mission_ready(terrain, path)] or installed
            selected = installed[0] if installed else subscribed
        paths.append(selected)
    return tuple(paths)


def workshop_terrain_issue(terrain, preferred=()):
    packages = workshop_terrain_paths(terrain, preferred)
    for (item, title), package in zip(terrain.workshop_packages, packages, strict=True):
        if not workshop_addons_ready(package):
            return (f"{terrain.name} needs {title} (Steam Workshop item {item}). "
                    "Finish the download in Steam.")
    if not workshop_mission_ready(terrain, packages[0]):
        return ("LuxRedux is missing its Lux mission files. "
                "Finish the Workshop download or verify the subscription in Steam.")
    return None


def workshop_item_id(path):
    metadata = path / "meta.cpp"
    if metadata.is_file():
        match = re.search(r"(?m)^\s*publishedid\s*=\s*(\d+)\s*;", metadata.read_text(errors="replace"))
        if match:
            return match[1]
    return None


def workshop_source_id(path):
    """Identify Steam downloads and explicitly selected Workshop copies."""
    if path.parent == WORKSHOP.resolve() and path.name.isdecimal():
        return path.name
    if path.parent == CONSOLE_WORKSHOP.resolve() and path.name.startswith("item_"):
        item = path.name.removeprefix("item_")
        if item.isdecimal():
            return item
    return workshop_item_id(path)


def record_fingerprint(record):
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode("utf-8")).hexdigest()


def installed_realism_mod(value):
    path = Path(value).resolve()
    workshop_path = tuple(part.casefold() for part in path.parts[-5:-1])
    for name, item in REALISM_MODS.items():
        staged = ROOT / "mods" / name
        if path == staged or (workshop_path == ("steamapps", "workshop", "content", "221100") and path.name == item):
            return staged
    published_id = workshop_item_id(path)
    return next((ROOT / "mods" / name for name, item in REALISM_MODS.items() if item == published_id), None)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


if os.name == "nt":
    import msvcrt
    from ctypes import wintypes

    class _FileBasicInfo(ctypes.Structure):
        _fields_ = [(name, ctypes.c_longlong) for name in
                    ("created", "accessed", "written", "changed")] + [("attributes", wintypes.DWORD)]

    _file_info = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
    _file_info.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _file_info.restype = wintypes.BOOL


def _file_change_time(stream, stat):
    if os.name != "nt":
        return stat.st_ctime_ns
    # Python's st_ctime is creation time on Windows. The NTFS change time
    # also invalidates an in-place update that restores the old write time.
    info = _FileBasicInfo()
    if _file_info(msvcrt.get_osfhandle(stream.fileno()), 0, ctypes.byref(info), ctypes.sizeof(info)):
        return info.changed or None
    return None


def _file_stamp(stat):
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns,
            getattr(stat, "st_birthtime_ns", None)]


class LaunchFingerprints:
    """Cache launch-time SHA-256 results for an unchanged file identity."""

    def __init__(self, path):
        self.path = path
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        self.cached = data["files"] if isinstance(data, dict) and data.get("schema") == 1 and isinstance(data.get("files"), dict) else {}
        self.checked = {}

    def fingerprint(self, path, expected=None):
        path = Path(path)
        key = os.path.normcase(str(path.resolve(strict=True)))
        entry = self.checked.get(key, self.cached.get(key))
        for delay in (0, 0.05, 0.15, 0.30):
            if delay:
                time.sleep(delay)
            before = path.stat()
            stamp = _file_stamp(before)
            with path.open("rb") as stream:
                change = _file_change_time(stream, before)
                identity = stamp + [change]
                cacheable = before.st_ino != 0 and change is not None
                if (cacheable and isinstance(entry, list) and len(entry) == 2 and entry[0] == identity
                        and isinstance(entry[1], str) and re.fullmatch(r"[0-9a-f]{64}", entry[1])
                        and (expected is None or entry[1] == expected)):
                    result = entry[1]
                else:
                    result = hashlib.file_digest(stream, "sha256").hexdigest()
                after = path.stat()
                changed = _file_stamp(after) != stamp or _file_change_time(stream, after) != change
            if changed:
                # Retry with a fresh handle and hash after a metadata transition.
                entry = None
                self.checked.pop(key, None)
                continue
            if cacheable and (expected is None or result == expected):
                self.checked[key] = [identity, result]
            return result
        raise RuntimeError(f"File changed while checking it. Let its update finish, then retry: {path.name}")

    def save(self):
        files = self.cached | self.checked
        if files == self.cached:
            return
        from session_store import atomic_json

        try:
            atomic_json(self.path, {"schema": 1, "files": files})
        except OSError:
            # Cache failure must never block a correctly verified launch.
            pass


def write_changed(path, data):
    path = Path(path)
    if isinstance(data, str): data = data.encode("utf-8")
    if not path.exists() or path.read_bytes() != data:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def fingerprints(folder, suffixes=None, hash_file=None):
    hash_file = hash_file or digest
    return {p.relative_to(folder).as_posix(): hash_file(p) for p in sorted(folder.rglob("*"))
            if p.is_file() and (suffixes is None or p.suffix.lower() in suffixes)}


def terrain_fingerprints(folder):
    return fingerprints(folder, {".pbo", ".ebo", ".bisign"})


def verify_terrain(terrain, client, server):
    from session_store import atomic_json, read_json

    expected = json.loads(LOCK.read_text()).get("terrain_packages", {}).get(terrain.id, {})
    cache_path = ROOT / "session-runtime" / f"verified-{terrain.id}.json"
    cached = read_json(cache_path, {})
    checked = {}
    for side, base in (("client", client), ("server", server)):
        if not expected.get(side):
            raise RuntimeError(f"{terrain.name} map verification data is missing.")
        for name, wanted in expected[side].items():
            path = base / terrain.id / name
            if not path.is_file():
                raise RuntimeError(f"{terrain.name} needs its {terrain.dlc} map files. Verify the DayZ installation in Steam.")
            stat = path.stat()
            key = f"{side}/{name}"
            stamp = [str(path.resolve()), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, wanted]
            if cached.get(key) != stamp and digest(path) != wanted:
                raise RuntimeError(f"{terrain.name} map files differ from this PREDATE build. Verify the DayZ installation in Steam.")
            checked[key] = stamp
    if checked != cached: atomic_json(cache_path, checked)


def mod_version(folder):
    cpp = folder / "mod.cpp"
    if cpp.exists():
        match = re.search(r'version\s*=\s*"([^"]+)"', cpp.read_text(errors="replace"))
        if match: return match[1]
    if folder.name == "@DabsFramework":
        pbo = next((p for p in folder.rglob("*.pbo") if p.name.lower() == "scripts.pbo"), None)
        if pbo:
            match = re.search(rb'DABSFRAMEWORK_([0-9_]+)', pbo.read_bytes())
            if match: return match[1].decode().replace("_", ".")
    return "not declared; identified by file hashes"


def executable_versions(*paths):
    if not all(path.is_file() for path in paths):
        raise RuntimeError("DayZ files are missing or incomplete. Finish updating DayZ and DayZ Server in Steam.")
    quoted = ["'" + str(path).replace("'", "''") + "'" for path in paths]
    command = "; ".join(f"(Get-Item -LiteralPath {path}).VersionInfo.FileVersion" for path in quoted)
    output = subprocess.run(["powershell", "-NoProfile", "-Command", command],
        capture_output=True, text=True, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    versions = output.stdout.splitlines()
    if len(versions) != len(paths) or any(not re.fullmatch(r"\d+(?:\.\d+)+", value.strip()) for value in versions):
        raise RuntimeError("DayZ files are missing or incomplete. Finish updating DayZ and DayZ Server in Steam.")
    return tuple(value.strip() for value in versions)


def engine_files(hash_file):
    server = STEAM / "common/DayZServer"
    client = STEAM / "common/DayZ"
    native = {}
    for folder in ("addons", "dta"):
        native.update({folder + "/" + name: sha for name, sha in
                       fingerprints(server / folder, {".pbo", ".bisign"}, hash_file).items()})
    for p in server.iterdir():
        if p.is_file() and p.suffix.lower() in {".exe", ".dll", ".gproj"}:
            native[p.name] = hash_file(p)
    return {"server": native,
            "client": {name: hash_file(client / name) for name in ("DayZ_x64.exe", "DayZDiag_x64.exe")}}


def collect(hash_file=None):
    hash_file = hash_file or digest
    tools = STEAM / "common/DayZ Tools/Bin"
    version, = executable_versions(STEAM / "common/DayZServer/DayZServer_x64.exe")
    return {"schema": 1, "dayz_version": version, **engine_files(hash_file),
            "tools": {name: hash_file(tools / name) for name in
                      ("PboUtils/FileBank.exe", "DsUtils/DSSignFile.exe", "DsUtils/DSCreateKey.exe")},
            "dependencies": {name: {"workshop_id": item, "version": mod_version(ROOT / "mods" / name),
                "files": fingerprints(ROOT / "mods" / name, hash_file=hash_file)} for name, item in DEPENDENCIES.items()},
            **{item.mission_lock: json.loads((ROOT / "source/mission" / item.base_manifest).read_text())
               for item in maps.TERRAINS.values() if item.base_manifest}}


def native_mission_files(terrain, hash_file=digest):
    manifest = ROOT / "source/mission" / terrain.base_manifest
    source = STEAM / "common/DayZServer/mpmissions" / terrain.native_mission
    files = json.loads(manifest.read_text())
    if any(not (source / name).is_file() for name in files):
        raise RuntimeError(f"{terrain.name} mission files are missing. Finish updating DayZ Server in Steam.")
    return {name: hash_file(source / name) for name in files}


def prepare_runtime(terrain, *, diagnostic):
    """Use the current complete Steam installation without changing the source release lock."""
    import build

    server = STEAM / "common/DayZServer"
    client = STEAM / "common/DayZ"
    cache = LaunchFingerprints(ROOT / "session-runtime/launch-release-fingerprints.json")
    hash_file = cache.fingerprint
    active_client = client / ("DayZDiag_x64.exe" if diagnostic else "DayZ_x64.exe")
    version, client_version = executable_versions(server / "DayZServer_x64.exe", active_client)
    if version != client_version:
        raise RuntimeError("DayZ and DayZ Server are on different versions. Finish updating both in Steam.")
    engine = engine_files(hash_file)
    if any(not any(name.startswith(folder + "/") and name.lower().endswith(".pbo")
                   for name in engine["server"]) for folder in ("addons", "dta")):
        raise RuntimeError("DayZ Server files are incomplete. Finish updating DayZ Server in Steam.")
    runtime = ROOT / "runtime"
    def runtime_mismatches():
        return {name for name, expected in engine["server"].items()
                if "/" not in name and (not (runtime / name).is_file() or hash_file(runtime / name) != expected)}
    refresh = runtime_mismatches()
    if refresh or any(not (runtime / name).is_dir() for name in ("addons", "dta", "mpmissions")):
        build.stage_dayz_runtime(refresh)
        if runtime_mismatches():
            raise RuntimeError("DayZ Server changed while preparing the hunt. Finish the Steam update and retry.")

    dependencies, changes = {}, {}
    for name, item in DEPENDENCIES.items():
        source, staged = WORKSHOP / item, ROOT / "mods" / name
        installed = fingerprints(staged, hash_file=hash_file)
        if source.is_dir():
            if not workshop_addons_ready(source):
                raise RuntimeError(f"Workshop update is incomplete for {name}. Finish downloading it in Steam.")
            current = fingerprints(source, hash_file=hash_file)
            if current != installed:
                changes[name] = item
        elif workshop_addons_ready(staged):
            current = installed
        else:
            raise RuntimeError(f"Workshop dependency is missing: {name}. Finish downloading it in Steam.")
        dependencies[name] = {"workshop_id": item, "files": current}
    if changes:
        build.stage_dependencies(changes, dependencies)
        for name in changes:
            if fingerprints(ROOT / "mods" / name, hash_file=hash_file) != dependencies[name]["files"]:
                raise RuntimeError(f"Workshop update changed while preparing {name}. Finish the update in Steam and retry.")

    map_files = {}
    if terrain.dlc:
        for side, base in (("client", client), ("server", server)):
            files = fingerprints(base / terrain.id, {".pbo", ".ebo", ".bisign"}, hash_file)
            if not any(Path(name).suffix in {".pbo", ".ebo"} for name in files):
                raise RuntimeError(f"{terrain.name} needs its {terrain.dlc} map files. Finish the DayZ download in Steam.")
            map_files[side] = files
    mission = native_mission_files(terrain, hash_file) if terrain.base_manifest else None
    cache.save()
    return {"dayz": version, "fingerprint": record_fingerprint({
        **engine, "dependencies": dependencies, "map_files": map_files, "mission": mission,
    })}, mission


def verify(*, launch=False, refresh=False):
    if not LOCK.exists():
        raise RuntimeError("No release lock. Review installed versions, then run py -3 scripts/build.py --accept-dependency-update.")
    expected = json.loads(LOCK.read_text())
    if launch:
        cache = LaunchFingerprints(ROOT / "session-runtime" / "launch-release-fingerprints.json")
        wanted = {}
        for base, entries in ((STEAM / "common/DayZServer", expected["server"]),
                              (STEAM / "common/DayZ", expected["client"]),
                              (STEAM / "common/DayZ Tools/Bin", expected["tools"])):
            wanted.update({base / name: sha for name, sha in entries.items()})
        for name, info in expected["dependencies"].items():
            wanted.update({ROOT / "mods" / name / part: sha for part, sha in info["files"].items()})
        wanted.update({ROOT / "runtime" / name: sha for name, sha in expected["server"].items() if "/" not in name})

        def hash_file(path):
            return cache.fingerprint(path, wanted.get(path))

    else:
        hash_file = digest
    actual = collect(hash_file)
    changes = [key for key in actual if actual[key] != expected.get(key)]
    if changes and (not refresh or changes != ["dependencies"]):
        raise RuntimeError("Release inputs changed: " + ", ".join(changes) +
                           ". Review updates explicitly; the build has not replaced dependencies.")
    # Runtime executable/DLL copies must match the locked Steam installation too.
    runtime_changes = []
    for name, sha in expected["server"].items():
        if "/" in name:
            continue
        path = ROOT / "runtime" / name
        actual_hash = hash_file(path) if path.is_file() else None
        if actual_hash != sha:
            if not refresh:
                raise RuntimeError(f"Runtime does not match the release lock: {name}")
            runtime_changes.append(name)
    if launch:
        cache.save()
    if changes or runtime_changes:
        import build

        repairs = {name: item for name, item in DEPENDENCIES.items()
                   if actual["dependencies"][name] != expected["dependencies"][name]}
        build.stage_dependencies(repairs, expected["dependencies"])
        if runtime_changes:
            build.stage_dayz_runtime(runtime_changes)
        return verify(launch=launch)
    return expected


def accept():
    data = collect()
    data["terrain_packages"] = {
        item.id: {"client": terrain_fingerprints(STEAM / "common/DayZ" / item.id),
                  "server": terrain_fingerprints(STEAM / "common/DayZServer" / item.id)}
        for item in maps.TERRAINS.values() if item.dlc}
    write_changed(LOCK, json.dumps(data, indent=2, sort_keys=True) + "\n")
    return data


def source_fingerprint():
    return {"source/" + name: sha for name, sha in fingerprints(ROOT / "source").items()}
