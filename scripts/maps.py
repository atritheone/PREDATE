"""Map identity shared by mission setup, operation storage and the launcher."""
from dataclasses import dataclass


DEFAULT_MAP = "chernarusplus"


@dataclass(frozen=True)
class Terrain:
    id: str
    name: str
    size: int
    base_manifest: str | None
    start_date: str = "09/20"
    dlc: str | None = None
    workshop_packages: tuple[tuple[str, str], ...] = ()
    world_name: str | None = None

    @property
    def mission_lock(self):
        if self.id == DEFAULT_MAP:
            return "mission_base"
        if self.id == "enoch":
            return "livonia_mission_base"
        return self.id + "_mission_base"

    @property
    def mission(self):
        return f"solo.{self.world_name or self.id}"

    @property
    def native_mission(self):
        return f"dayzOffline.{self.world_name or self.id}"

    @property
    def workshop_id(self):
        return self.workshop_packages[0][0] if self.workshop_packages else None

    def workshop_mission(self, package):
        return package / "mpmissions" / self.native_mission

    def workshop_mission_files(self, package):
        native = self.workshop_mission(package)
        files = [*native.glob("cfg*.xml"), *native.glob("cfg*.json"),
                 *native.glob("map*.xml"), native / "areaflags.map"]
        for folder in ("db", "env", "pra"):
            files.extend(path for path in (native / folder).rglob("*")
                         if path.suffix.casefold() in {".xml", ".json", ".map"})
        return sorted(path for path in files if path.is_file())


TERRAINS = {
    DEFAULT_MAP: Terrain(DEFAULT_MAP, "Chernarus", 15360, "base-files.json"),
    "enoch": Terrain("enoch", "Livonia", 12800, "base-files.enoch.json"),
    "sakhal": Terrain("sakhal", "Sakhal", 15360, "base-files.sakhal.json", "02/01", "Frostline"),
    "nasdara": Terrain("nasdara", "Nasdara", 16384, "base-files.nasdara.json", "04/30", "Badlands"),
    "lux": Terrain("lux", "Lux", 15360, None, "06/01", world_name="Lux", workshop_packages=(
        ("3371742728", "LuxRedux"),
        ("3822795355", "LuxReduxNavmeshFix"),
    )),
}


def terrain(value=DEFAULT_MAP):
    if not isinstance(value, str) or value not in TERRAINS:
        raise ValueError("Choose a supported hunt map.")
    return TERRAINS[value]


def operation_terrain(metadata):
    return terrain(metadata.get("map", DEFAULT_MAP))
