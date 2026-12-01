"""Availability of optional terrain files. DayZ checks DLC ownership before joining."""
import maps
import release


def files_ready(terrain):
    client = release.STEAM / "common/DayZ"
    server = release.STEAM / "common/DayZServer"
    for base in (client, server):
        if not any(path.is_file() and path.suffix.lower() in {".pbo", ".ebo"}
                   for path in (base / terrain.id).glob("*")):
            return False
    return (server / "mpmissions" / terrain.native_mission / "db/events.xml").is_file()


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
