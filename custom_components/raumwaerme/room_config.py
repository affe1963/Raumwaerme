"""Read both dev06 config entries and the editable dev07 helper options."""
def room_config(entry):
    return dict(entry.options.get("room", entry.data))


def sync_overlap(config, entries, own_id=None):
    """No active synchronization for devices reused in another room entry."""
    members = set(config.get("climates", ()))
    for entry in entries:
        if entry.entry_id == own_id:
            continue
        other = room_config(entry)
        if (config.get("sync_enabled") or other.get("sync_enabled") or config.get("schedule_control_enabled") or other.get("schedule_control_enabled")) and members.intersection(other.get("climates", ())):
            return True
    return False


def validate(data, entries=(), own_id=None):
    from .measurements import MODES
    mode = data.get("temperature_source", "external")
    if mode not in MODES:
        return {"base":"invalid_source"}
    if not data.get("name","").strip():
        return {"name":"invalid_name"}
    if not data.get("climates"):
        return {"climates":"missing_climate"}
    if len(set(data["climates"])) != len(data["climates"]):
        return {"climates":"duplicate_climate"}
    if data.get("sync_enabled") and len(data["climates"]) < 2:
        return {"sync_enabled":"sync_needs_two"}
    if not (data.get("outdoor") or data.get("weather")):
        return {"base":"missing_outside"}
    indoor = data.get("indoor") if mode != "thermostats" else None
    if mode != "thermostats" and not indoor:
        return {"indoor":"missing_indoor"}
    if indoor and indoor == data.get("outdoor"):
        return {"outdoor":"same_sensor"}
    if indoor and any(entry.entry_id != own_id and room_config(entry).get("indoor") == indoor
                      for entry in entries):
        return {"indoor":"duplicate_room"}
    if mode == "thermostats" and any(entry.entry_id != own_id and
            set(room_config(entry).get("climates",())) == set(data["climates"]) for entry in entries):
        return {"climates":"duplicate_room"}
    if sync_overlap(data, entries, own_id):
        return {"climates":"sync_overlap"}
    return {}
