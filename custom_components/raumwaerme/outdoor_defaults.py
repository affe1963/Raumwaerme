"""Pure preview of site/building/room outdoor source inheritance.

Missing key = inherit; explicit None = disable that source. No data fetching,
network calls, sensor modifications or HA configuration in this module.
"""
FIELDS = {
    'temperature': ('sensor.',),
    'humidity': ('sensor.',),
    'weather': ('weather.',),
    'rain': ('sensor.', 'binary_sensor.'),
    'wind': ('sensor.',),
    'wind_gust': ('sensor.',),
    'wind_direction': ('sensor.',),
    'rain_rate': ('sensor.',),
    'rain_total': ('sensor.',),
    'solar': ('sensor.',),
    'illuminance': ('sensor.',),
    'uv_index': ('sensor.',),
    'pressure': ('sensor.',),
}


def resolve_outdoor_sources(sites, site_id, building_id=None, room_overrides=None):
    if site_id not in sites:
        raise ValueError('Unbekannter Standort; keine fremden Werte übernehmen')
    site = sites[site_id]
    layers = [('Standort', site.get('sources', {}))]
    if building_id is not None:
        if building_id not in site.get('buildings', {}):
            raise ValueError('Unbekanntes Gebäude am gewählten Standort')
        layers.append(('Gebäude', site['buildings'][building_id]))
    layers.append(('Raum', room_overrides or {}))
    result = {key: {'entity_id': None, 'origin': None} for key in FIELDS}
    for origin, sources in layers:
        for field, entity in sources.items():
            if field not in FIELDS or (entity is not None and (
                    not isinstance(entity, str) or not entity.startswith(FIELDS[field])
                    or not entity.split('.', 1)[1])):
                raise ValueError('Ungültige Quellenzuordnung: ' + str(field))
            result[field] = {'entity_id': entity, 'origin': origin}
    return result
