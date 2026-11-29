"""Availability of optional terrain files. DayZ checks DLC ownership before joining."""
from functools import lru_cache

import maps
import release
import session_store as store
import world


@lru_cache(maxsize=1)
def packages(lock_stamp):
    return store.read_json(release.LOCK, {}).get("terrain_packages", {})


def files_ready(terrain):
    checks = packages(release.LOCK.stat().st_mtime_ns).get(terrain.id, {})
    for side, base in (("client", world.CLIENT), ("server", world.SERVER)):
        files = checks.get(side)
        if not files or any(not (base / terrain.id / name).is_file() for name in files):
            return False
    return (world.SERVER / "mpmissions" / terrain.native_mission / "db/events.xml").is_file()


def unavailable_reason(terrain):
    if terrain.workshop_id:
        return release.workshop_terrain_issue(terrain)
    if terrain.dlc and not files_ready(terrain):
        return (f"{terrain.name} needs its {terrain.dlc} map files. "
                "Finish the DayZ download in Steam and reopen PREDATE.")
    return None


def require_files(map_id):
    reason = unavailable_reason(maps.terrain(map_id))
    if reason:
        raise ValueError(reason)
