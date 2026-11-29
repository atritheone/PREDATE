"""World metadata, launcher preferences and validated save snapshots."""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
from random import SystemRandom
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
import zipfile
import mod_presets
import lifetime_play_time
import loadouts
import maps
import spawn_points
import presentation
import release
import score_statistics
import workshop_lasers
from contextlib import closing

from app_runtime import ROOT, saves_directory
SCHEMA = 1
DEFAULTS = {"schema": SCHEMA, "selected_world": "main", "reconnect_grace": 30,
            "extra_mods": [], "backup_limit": 20,
            "receiver_scale": 100, "receiver_high_contrast": False}


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
        # Windows readers and sync/indexing tools can briefly deny replacement
        # even though the destination is writable. Retain the old complete file
        # and retry the same complete temporary file for a bounded interval.
        for attempt in range(6):
            try:
                os.replace(temporary, path)
                break
            except OSError as error:
                transient = isinstance(error, PermissionError) or getattr(error, 'winerror', None) in (5, 32, 33)
                if not transient or attempt == 5: raise
                time.sleep(0.01 * (2 ** attempt))
    finally:
        temporary.unlink(missing_ok=True)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def callsign():
    try:
        profile = read_json(ROOT / "config/player-profile.local.json", {})
    except (OSError, ValueError):
        return ""
    name = profile.get("callsign") if isinstance(profile, dict) else None
    return name.strip() if isinstance(name, str) else ""


def save_callsign(value):
    if not isinstance(value, str):
        raise ValueError("Enter a callsign of up to 32 characters.")
    name = value.strip()
    if len(name) > 32 or any(char in name for char in "\r\n\0"):
        raise ValueError("Enter a single-line callsign of up to 32 characters.")
    atomic_json(ROOT / "config/player-profile.local.json", {"callsign": name})
    return name


def preferences():
    saved = read_json(ROOT / "config/launcher-settings.local.json", {})
    if saved.get("schema", 1) != SCHEMA:
        raise ValueError("Unsupported launcher settings version")
    result = DEFAULTS | saved
    result.pop("offline", None)
    result["extra_mods"] = mod_presets.optional_paths(result["extra_mods"])
    return result


def validate_mods(values):
    mod_presets.validate_paths(values)
    core = {(ROOT / "mods" / name).resolve() for name in (*release.DEPENDENCIES, "@Predate")}
    for value in values:
        if Path(value).resolve() in core:
            raise ValueError(f"PREDATE already loads this standard mod: {value}")


def verify_operation_mods(profile):
    info = metadata(profile)
    terrain = maps.operation_terrain(info)
    cache = release.LaunchFingerprints(ROOT / "session-runtime" / "launch-operation-fingerprints.json")
    verified = verify_saved_mods(info, terrain, cache)
    workshop_lasers.verify_pair(verified)
    cache.save()
    if 'mod_lock' not in info:
        info['mod_lock'] = verified
        atomic_json(world_path(profile)/'operation.json', info)
    return verified


def verify_saved_mods(operation, terrain, cache=None):
    mods = operation["extra_mods"]
    if terrain.workshop_id:
        issue = release.workshop_terrain_issue(terrain, mods)
        if issue:
            raise ValueError(issue)
        paths = {Path(value).resolve() for value in mods}
        if not operation.get("mod_lock") or not paths.issuperset(release.workshop_terrain_paths(terrain, mods)):
            raise ValueError(f"This {terrain.name} hunt is missing its recorded Workshop terrain or navigation fix.")
    validate_mods(mod_presets.optional_paths(mods))
    return mod_presets.verify(mods, operation.get("mod_lock"), cache, terrain=terrain)


def save_preferences(values):
    result = preferences() | values
    result.pop("offline", None)
    result["reconnect_grace"] = int(result["reconnect_grace"])
    if not 0 <= result["reconnect_grace"] <= 120:
        raise ValueError("Reconnect grace must be between 0 and 120 seconds")
    result["backup_limit"] = int(result["backup_limit"])
    if not 1 <= result["backup_limit"] <= 200:
        raise ValueError("Backup retention must be between 1 and 200 snapshots")
    # A missing future-operation preset must not prevent continuing an existing
    # operation that has its own valid, independent preset.
    if "extra_mods" in values:
        result["extra_mods"] = mod_presets.optional_paths(result["extra_mods"])
        validate_mods(result["extra_mods"])
    presentation.validate(result)
    atomic_json(ROOT / "config/launcher-settings.local.json", result)
    return result


def world_path(profile):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", profile):
        raise ValueError("Invalid world identifier")
    return ROOT / "world" if profile == "main" else saves_directory(ROOT) / profile


def existing_world_path(profile):
    path = world_path(profile)
    if profile != "main" and not path.is_dir():
        raise ValueError("That hunt no longer exists.")
    return path


def metadata(profile):
    path = world_path(profile) / "operation.json"
    saved = read_json(path)
    if saved is not None:
        if saved.get("schema") != SCHEMA: raise ValueError("Unsupported operation metadata")
        return {**saved, "map": maps.operation_terrain(saved).id}
    return {"schema": SCHEMA, "id": profile, "name": "Original Hunt" if profile == "main" else profile,
            "created": None, "extra_mods": [], "map": maps.DEFAULT_MAP,
            "kind": "operation" if profile == "main" else "validation"}


def display_name(profile):
    operation = metadata(profile)
    imported = read_json(ROOT / "session-runtime/original-import.json", {}) or {}
    if imported.get("profile") == profile and operation["name"] == "Current operation":
        return "Current Hunt"
    return operation["name"]


def worlds():
    import world
    values = [] if world.stable_fallback() else [metadata("main")]
    for path in sorted(saves_directory(ROOT).glob("*/operation.json")):
        item = read_json(path)
        if item and item.get("kind") == "operation": values.append({**item, "map": maps.operation_terrain(item).id})
    return values


def life_scores(profile_dir):
    for path in profile_dir.glob("PredateLifeScore-*.json"):
        try:
            life = read_json(path)
        except (OSError, ValueError):
            continue
        if isinstance(life, dict) and life.get("Version") in (1, 2):
            yield life


def profile_stats():
    saves = list(saved_scores())
    play_times = [(operation, score_statistics.played_seconds(state, lives))
                  for operation, state, lives in saves]
    if not any(operation["id"] == "main" for operation, _, _ in saves) and world_path("main").is_dir():
        play_times.append((metadata("main"), saved_play_seconds(world_path("main"))))
    lifetime = lifetime_play_time.total(ROOT, play_times, is_player_operation)
    return score_statistics.summarize(((state, lives) for _, state, lives in saves), lifetime_seconds=lifetime)


def is_player_operation(operation):
    profile = operation.get("id")
    if (operation.get("kind", "operation") != "operation" or not isinstance(profile, str)
            or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", profile)
            or profile.startswith(("validation-", "crashlab-", "op-recording-", "op-inputcheck-"))):
        return False
    try:
        current = read_json(world_path(profile) / "operation.json", {})
    except (OSError, ValueError):
        return False
    return isinstance(current, dict) and current.get("kind", "operation") == "operation"


def read_saved_scores(save):
    profile = save / "profile"
    try:
        state = read_json(profile / "PredateWorldState.json", {})
    except (OSError, ValueError):
        state = {}
    return state if isinstance(state, dict) else {}, list(life_scores(profile))


def saved_play_seconds(save):
    return score_statistics.played_seconds(*read_saved_scores(save))


def remember_checkpoint(operation, seconds):
    if not is_player_operation(operation):
        return True
    try:
        lifetime_play_time.remember(ROOT, operation, seconds)
        return True
    except (OSError, sqlite3.Error) as error:
        print(f"Could not update lifetime play time: {error}", flush=True)
        return False


def saved_scores():
    for operation in worlds():
        save = world_path(operation["id"])
        if not save.is_dir():
            continue
        yield operation, *read_saved_scores(save)


def delete_operation(profile):
    if profile == "main":
        raise ValueError("The original hunt is protected.")
    path = existing_world_path(profile)
    if path.resolve() != ROOT.resolve() / path.parent.name / profile:
        raise ValueError("Select a save stored in the hunt folder.")
    info = metadata(profile)
    if info.get("id") != profile or info.get("kind") != "operation":
        raise ValueError("That hunt no longer exists.")

    lifetime_play_time.remember(ROOT, info, saved_play_seconds(path))
    selected = preferences()["selected_world"] == profile
    fallback = next((item["id"] for item in worlds() if item["id"] != profile), "") if selected else ""
    staging = Path(tempfile.mkdtemp(prefix=".deleted-", dir=path.parent))
    removed = staging / path.name
    try:
        path.rename(removed)
        try:
            if selected:
                save_preferences({"selected_world": fallback})
        except Exception:
            removed.rename(path)
            raise
    except Exception:
        if not removed.exists():
            staging.rmdir()
        raise
    try:
        shutil.rmtree(staging)
    except OSError as error:
        print(f"Could not clean up deleted hunt files in {staging}: {error}", flush=True)


def new_id():
    return "op-" + datetime.now().strftime("%y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]


OPPONENT_COUNTS = (1, 3, 6, 15, 30, 50, 100)
MAX_OPPONENT_COUNT = 100
DEFAULT_OPPONENT_COUNT = MAX_OPPONENT_COUNT


def validate_opponent_count(value):
    if type(value) is not int or not 1 <= value <= MAX_OPPONENT_COUNT:
        raise ValueError("Enter a whole number from 1 to 100 opponents")
    return value


def editable_operation(profile):
    path = existing_world_path(profile)
    if not path.is_dir() or path.resolve() != ROOT.resolve() / path.relative_to(ROOT):
        raise ValueError("Select a save stored in the hunt folder.")
    info = metadata(profile)
    if info.get("id") != profile or info.get("kind") != "operation":
        raise ValueError("That hunt no longer exists.")
    config_path = path / "profile/PredateConfig.json"
    if not config_path.resolve().is_relative_to(path.resolve()):
        raise ValueError("Select a save stored in the hunt folder.")
    config = read_json(config_path, {})
    if not isinstance(config, dict):
        raise ValueError("This hunt's settings could not be read.")
    return path, info, config


def edit_settings(profile):
    import operation_setup

    path, info, config = editable_operation(profile)
    map_id = info["map"]
    selected_spawn = info.get("spawn_selection")
    if selected_spawn is None:
        selected_spawn = {"preset": "original"}
        if config.get("ExplicitPlayerStart") or (
            config.get("PlayerStart") and config["PlayerStart"] not in ([4500, 0, 6500], "4500 0 6500")
        ):
            position = config["PlayerStart"]
            if isinstance(position, str):
                position = [float(value) for value in position.split()]
            x, _, z = position
            selected_spawn = next(
                ({"preset": point["id"]} for point in spawn_points.options(map_id)
                 if (point["x"], point["z"]) == (x, z)), {"x": x, "z": z})
    hour, minute = config.get("StartHour", -1), config.get("StartMinute", 0)
    if hour < 0:
        state = read_json(path / "profile/PredateWorldState.json", {}) or {}
        hour, minute = state.get("Hour", 12), state.get("Minute", 0)
    delay = config.get("OperatorRespawnDelay", 7)
    if delay == 120 and not config.get("OperatorRespawnRulesVersion"):
        delay = 7
    setup = {"startHour": hour, "startMinute": minute, "dayNightCycle": not config.get("FreezeTimeOfDay", False),
             "weather": config.get("WeatherPreset") or "clear",
             "enemyRespawns": bool(config.get("EnableOperatorRespawns", False)),
             "respawnDelay": int(delay), "playerOutfit": config.get("PlayerOutfit") or loadouts.definitions()["DefaultOutfit"]}
    if config.get("HasCustomInventory"):
        setup["inventory"] = config.get("PlayerInventory", [])
    if not any(option["id"] == setup["weather"] for option in operation_setup.weather_options(map_id)):
        setup["weather"] = "clear"
    return {"name": display_name(profile), "map": map_id, "loadout": config.get("PlayerLoadout") or "m4a1",
            "opponents": config.get("OpponentCount", 1), "spawn": selected_spawn, "setup": setup,
            "availableLoadouts": loadouts.options(info["extra_mods"], pinned=True)}


def edit_operation(profile, name, loadout, opponents, spawn, setup):
    import operation_setup

    path, info, previous = editable_operation(profile)
    current = edit_settings(profile)
    name = name.strip()
    if not name or len(name) > 80: raise ValueError("Use a hunt name of 1–80 characters.")
    validate_opponent_count(opponents)
    kit = loadouts.get(loadout)
    rules = operation_setup.config(setup, info["map"])
    if "PlayerInventory" in rules:
        classes = {entry["ClassName"] for entry in rules["PlayerInventory"]}
        modern = loadouts.modern_data()
        if classes.intersection(item["id"] for item in modern["Catalog"]):
            configured = {Path(folder).resolve() for folder in info["extra_mods"]}
            packs = loadouts.workshop_paths({"Name": kit["Name"], **modern["Equipment"]}, info["extra_mods"])
            if any(pack.resolve() not in configured for pack in packs):
                raise ValueError("This hunt needs the weapon pack for that loadout. Choose gear available in this hunt.")
    config = previous | rules | {"PlayerLoadout": loadout, "OpponentCount": opponents, "OperatorRespawnRulesVersion": 1}
    if (setup["startHour"], setup["startMinute"]) != (current["setup"]["startHour"], current["setup"]["startMinute"]):
        config["ClockEditRevision"] = previous.get("ClockEditRevision", 0) + 1
    else:
        config["StartHour"] = previous.get("StartHour", -1)
        config["StartMinute"] = previous.get("StartMinute", 0)
    if opponents != current["opponents"]:
        roster = list(previous.get("OperatorRoster") or range(current["opponents"]))
        choices = [slot for slot in range(MAX_OPPONENT_COUNT) if slot not in roster]
        roster.extend(SystemRandom().sample(choices, max(0, opponents - len(roster))))
        config["OperatorRoster"] = roster
        config["EditedOpponentRoster"] = True
        if opponents > 1:
            config.update(EnableFairInformation=True, EnableSharedSignals=True, EnableStrategicHunter=True)
    if spawn != current["spawn"]:
        if spawn == {"preset": "original"}:
            point = next(point for point in spawn_points.options(info["map"]) if point["id"] == "original")
            config.update(spawn_points.config({"x": point["x"], "z": point["z"]}, info["map"]))
        else:
            config.update(spawn_points.config(spawn, info["map"]))
        config["SpawnEditRevision"] = previous.get("SpawnEditRevision", 0) + 1
    config_path = path / "profile/PredateConfig.json"
    existed = config_path.is_file()
    atomic_json(config_path, config)
    try:
        atomic_json(path / "operation.json", {**info, "name": name, "spawn_selection": spawn})
    except OSError:
        if existed:
            atomic_json(config_path, previous)
        else:
            config_path.unlink()
        raise


def create_operation(name, profile=None, extra_mods=None, hunt_defaults=True, player_loadout='m4a1',
                     opponent_count=1, footprints=True, spawn=None, setup=None, require_modern_gear=False,
                     map_id=maps.DEFAULT_MAP, randomize_operators=False):
    import operation_setup
    import world
    name = name.strip()
    if not name or len(name) > 80: raise ValueError("Use an operation name of 1–80 characters")
    validate_opponent_count(opponent_count)
    if not isinstance(footprints, bool): raise ValueError("Footprint clues must be true or false")
    kit = loadouts.get(player_loadout) if hunt_defaults else None
    terrain = maps.terrain(map_id)
    map_id = terrain.id
    player_start = spawn_points.config({"preset": "original"} if spawn is None else spawn, map_id)
    rules = operation_setup.config(setup, map_id) if setup is not None else {}
    if kit and kit.get("PlayerPreset") and not rules.get("HasCustomInventory"):
        raise ValueError("Workshop starting kits require a loadout from New Operation")
    mods = preferences()["extra_mods"] if extra_mods is None else mod_presets.optional_paths(extra_mods)
    if terrain.workshop_id:
        issue = release.workshop_terrain_issue(terrain, mods)
        if issue:
            raise ValueError(issue)
        packages = release.workshop_terrain_paths(terrain, mods)
        workshop_ids = {item for item, _ in terrain.workshop_packages}
        mods = [*(str(package) for package in packages),
                *(value for value in mods if Path(value).resolve() not in packages
                  and release.workshop_item_id(Path(value)) not in workshop_ids)]
    validate_mods(mods)
    custom_classes = {item["ClassName"] for item in rules.get("PlayerInventory", [])}
    uses_workshop_gear = any(item["id"] in custom_classes for item in loadouts.modern_data()["Catalog"])
    kit_requirements = loadouts.modern_data()["Equipment"] if require_modern_gear or uses_workshop_gear else kit
    if kit_requirements:
        configured = {Path(value).resolve() for value in mods}
        requirements = {"Name": kit["Name"] if kit else "Starting inventory", **kit_requirements}
        packs = loadouts.workshop_paths(requirements, mods)
        mods = [*mods, *(str(pack) for pack in packs if pack.resolve() not in configured)]
    if hunt_defaults:
        configured = {Path(value).resolve() for value in mods}
        pair = workshop_lasers.ready_pair(ROOT, loadouts.WORKSHOP)
        mods = [*mods, *(str(pack) for pack in pair if pack.resolve() not in configured)]
    cache = release.LaunchFingerprints(ROOT / "session-runtime" / "launch-operation-fingerprints.json")
    mod_lock = mod_presets.capture(mods, cache, terrain=terrain)
    workshop_lasers.verify_pair(mod_lock)
    cache.save()
    profile = profile or new_id()
    target = world_path(profile)
    if target.exists(): raise ValueError("That operation already exists; its saved data was retained")
    if map_id == maps.DEFAULT_MAP: world.select_profile(profile)
    else: world.select_profile(profile, map_id)
    if terrain.workshop_id:
        world.setup(workshop_lock=mod_lock)
    else:
        world.setup()
    if hunt_defaults:
        atomic_json(target / 'profile/PredateConfig.json', {
            'SchemaVersion': 1,
            'EnableFairInformation': True,
            'EnableSharedSignals': True,
            'EnableStrategicHunter': True,
            'PlayerLoadout': player_loadout,
            'RequireModernGear': require_modern_gear,
            'OpponentCount': opponent_count,
            'OperatorRoster': SystemRandom().sample(range(MAX_OPPONENT_COUNT), opponent_count) if randomize_operators else [],
            'RandomInitialSpawns': True,
            'EnableFootprints': footprints,
            'FootprintRulesVersion': 1,
            'EnableOperatorRespawns': True,
            'OperatorRespawnRulesVersion': 1,
            **player_start,
            **rules,
        })
    info = {"schema": SCHEMA, "id": profile, "name": name,
            "created": datetime.now(timezone.utc).isoformat(),
            "extra_mods": mods, "mod_lock": mod_lock, "kind": "operation", "map": map_id}
    if hunt_defaults:
        info["spawn_selection"] = spawn if spawn is not None else {"preset": "original"}
    atomic_json(target / "operation.json", info)
    return info


def digest(path):
    with Path(path).open("rb") as stream: return hashlib.file_digest(stream, "sha256").hexdigest()


def save_files(profile):
    base = world_path(profile)
    terrain = maps.operation_terrain(metadata(profile))
    for folder in ("storage", f"mission/{terrain.mission}/storage_1", "profile/ExpansionMod"):
        for path in sorted((base / folder).rglob("*")):
            if path.is_file(): yield path, path.relative_to(base).as_posix()
    for path in sorted((base / "profile").glob("Predate*.json")):
        if path.name in {"PredateSessionStatus.json", "PredateControl.json", "PredateFailure.json"}: continue
        yield path, path.relative_to(base).as_posix()
    zeroing = base / "client/PredateZeroing.json"
    if zeroing.is_file():
        yield zeroing, zeroing.relative_to(base).as_posix()


def snapshot(profile, session_id="", reason="manual"):
    import world
    # Startup has already verified and appended the operation's optional mods.
    # Selecting the same profile again would discard that prepared mod list.
    if world.PROFILE_NAME != profile:
        world.select_profile(profile)
    if world.running(): raise RuntimeError("A save snapshot requires a stopped server")
    folder = ROOT / "backups"
    folder.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = folder / f"{profile}-session-{stamp}.zip"
    staging = target.with_suffix(".partial")
    manifest = {"schema": SCHEMA, "operation": metadata(profile), "session_id": session_id,
                "reason": reason, "created": datetime.now(timezone.utc).isoformat(),
                "release": read_json(ROOT / "config/release-lock.json"), "files": {}}
    with zipfile.ZipFile(staging, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for path, name in save_files(profile):
            payload = path.read_bytes()
            manifest["files"][name] = hashlib.sha256(payload).hexdigest()
            archive.writestr(name, payload)
        archive.writestr("manifest.json", json.dumps(manifest, indent=2))
    validate_snapshot(staging)
    os.replace(staging, target)
    if not remember_checkpoint(manifest["operation"], saved_play_seconds(world_path(profile))):
        return target
    # Retention applies only to this tool's validated session snapshots of this world.
    older = sorted(folder.glob(f"{profile}-session-*.zip"), reverse=True)
    for old in older[preferences()["backup_limit"]:]: old.unlink()
    return target


def validate_snapshot(path):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)): raise ValueError("Duplicate backup entries")
        for name in names:
            item = PurePosixPath(name)
            if not item.parts or item.is_absolute() or ".." in item.parts or "\\" in name or ":" in name:
                raise ValueError("Unsafe backup path")
        manifest = json.loads(read_snapshot_entry(archive, "manifest.json"))
        if manifest.get("schema") != SCHEMA: raise ValueError("Unsupported backup schema")
        terrain = maps.operation_terrain(manifest["operation"])
        if set(names) != set(manifest["files"]) | {"manifest.json"}:
            raise ValueError("Backup manifest does not match its files")
        for name, expected in manifest["files"].items():
            parts = PurePosixPath(name).parts
            if parts[0] == "mission" and (len(parts) < 4 or parts[1:3] != (terrain.mission, "storage_1")):
                raise ValueError("Backup mission storage does not match the hunt map.")
            payload = read_snapshot_entry(archive, name)
            if hashlib.sha256(payload).hexdigest() != expected: raise ValueError(f"Backup hash mismatch: {name}")
            if name.endswith("players.db"):
                with tempfile.TemporaryDirectory(prefix="predate-db-") as temporary:
                    database = Path(temporary) / "players.db"
                    database.write_bytes(payload)
                    with closing(sqlite3.connect(database)) as db:
                        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                            raise ValueError("Character database integrity check failed")
        return manifest


def read_snapshot_entry(archive, name):
    # A complete ZipFile.read validates CRC. Share that pass with the
    # SHA-256 check and SQLite integrity check.
    try:
        return archive.read(name)
    except zipfile.BadZipFile as error:
        raise ValueError("Backup ZIP checksum failed") from error


def backups():
    result = []
    for path in sorted((ROOT / "backups").glob("*-session-*.zip"), reverse=True):
        try:
            with zipfile.ZipFile(path) as archive: info = json.loads(archive.read("manifest.json"))
            operation = info["operation"]
            kind = operation.get("kind", "operation")
            # Integration checks retire their temporary operation after exercising
            # the real New/Restore actions; keep those snapshots out of normal UI.
            current = read_json(world_path(operation["id"]) / "operation.json", {})
            if current.get("kind") == "validation": kind = "validation"
            result.append({"file": path.name, "name": info["operation"]["name"],
                           "created": info["created"], "bytes": path.stat().st_size,
                           "kind": kind, "map": maps.operation_terrain(operation).id})
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            result.append({"file": path.name, "name": "Unreadable snapshot", "created": "", "bytes": path.stat().st_size})
    return sorted(result, key=lambda item: item.get('created', ''), reverse=True)


def restore_snapshot(filename, name):
    if Path(filename).name != filename: raise ValueError("Select a backup from the backup list")
    path = ROOT / "backups" / filename
    manifest = validate_snapshot(path)
    current = read_json(ROOT / "config/release-lock.json")
    terrain = maps.operation_terrain(manifest["operation"])
    if not release.snapshot_matches(manifest["release"], current, terrain.id):
        raise ValueError("This snapshot requires a different game/dependency release; its files were retained")
    cache = release.LaunchFingerprints(ROOT / "session-runtime" / "launch-operation-fingerprints.json")
    restored_mod_lock = verify_saved_mods(manifest["operation"], terrain, cache)
    cache.save()
    info = create_operation(name, extra_mods=manifest["operation"]["extra_mods"], hunt_defaults=False, map_id=terrain.id)
    base = world_path(info["id"])
    info["kind"] = "restoring"
    atomic_json(base / "operation.json", info)
    try:
        with zipfile.ZipFile(path) as archive:
            for relative, expected in manifest["files"].items():
                target = base / relative
                if not target.resolve().is_relative_to(base.resolve()): raise ValueError("Unsafe restore path")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(relative))
                if digest(target) != expected: raise ValueError("Restored file failed verification: " + relative)
    except Exception:
        info["kind"] = "incomplete"
        atomic_json(base / "operation.json", info)
        raise
    info["kind"] = "operation"
    info["extra_mods"] = manifest["operation"]["extra_mods"]
    if "spawn_selection" in manifest["operation"]:
        info["spawn_selection"] = manifest["operation"]["spawn_selection"]
    info['mod_lock'] = restored_mod_lock
    info["restored_from"] = filename
    inherited = saved_play_seconds(base)
    info["play_time_offset"] = inherited
    remember_checkpoint(manifest["operation"], inherited)
    atomic_json(base / "operation.json", info)
    return info
