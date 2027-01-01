"""Pure diagnostic preview; no IO, HA calls, alarms or heating commands.

Evidence must be supplied by a trusted future HA adapter, including timestamps,
verified sensor/device mappings and explicitly configured hydraulic group IDs.
A warm room alone is NOT evidence of current heat delivery.
"""
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class Reading:
    value: float
    ts: float

    def valid(self, now, max_age, low, high):
        return all(isinstance(v,(float,int)) and not isinstance(v,bool) and isfinite(v)
                   for v in (self.value,self.ts,now,max_age)) and (
                   0 <= now-self.ts <= max_age and low <= self.value <= high)


@dataclass(frozen=True)
class Signal:
    value: bool
    ts: float

    def is_value(self, now, value, max_age):
        return (self.value is value and isinstance(self.ts,(float,int))
                and not isinstance(self.ts,bool) and isfinite(self.ts)
                and 0 <= now-self.ts <= max_age)


@dataclass(frozen=True)
class Circuit:
    site: str
    building: str
    plant: str
    circuit: str

    def valid(self):
        return all(isinstance(v,str) and v.strip() for v in
                   (self.site,self.building,self.plant,self.circuit))


@dataclass(frozen=True)
class RoomHeat:
    room: str
    circuit: Circuit | None
    # True only from independent contemporary heat-delivery evidence, not room
    # temperature, HVAC mode/action, target, or mere valve-command acknowledgement.
    delivery: Signal | None = None


@dataclass(frozen=True)
class Thermostat:
    entity: str
    online: Signal | None = None
    battery_pct: Reading | None = None
    demand: Signal | None = None
    # "heating" reported by the thermostat; not proof of actual water flow.
    reported_heating: Signal | None = None
    # Adapter must attest these continuous intervals; a single current sample is not enough.
    stable_demand_since: float | None = None
    absent_heat_since: float | None = None
    local_delivery: Signal | None = None
    flow_lpm: Reading | None = None
    command_acknowledged: Signal | None = None  # Only an explicitly observed, timed-out command.
    motor_fault: Signal | None = None
    valve_fault: Signal | None = None
    # Only from an explicitly identified device and exposed diagnostic channel.
    ikea_e2497_code: str | None = None
    ikea_e2497_code_ts: float | None = None


@dataclass(frozen=True)
class Room:
    room: str
    circuit: Circuit | None
    temperature: Reading | None
    independent_temperature: bool = True
    # Caller guarantees the same unchanged source + heating target over the
    # interval, as well as a continuously present demand. Reset on any change.
    baseline: Reading | None = None
    stable_demand_since: float | None = None
    target: Reading | None = None
    devices: tuple[Thermostat,...] = ()
    window_closed: Signal | None = None


@dataclass(frozen=True)
class Limits:
    frost_warning: float = 10
    frost_urgent: float = 7
    frost_critical: float = 5
    response_minutes: float = 30
    minimum_rise: float = .3
    battery_warning: float = 15
    device_age: float = 7200
    temperature_age: float = 7200
    heat_evidence_age: float = 300
    # Threshold only for a suitable calibrated flow sensor on this radiator.
    zero_flow_max: float = .05

    def __post_init__(self):
        if not (0 <= self.frost_critical < self.frost_urgent < self.frost_warning <= 20
                and 5 <= self.response_minutes <= 360 and 0 < self.minimum_rise <= 5
                and 0 <= self.battery_warning <= 100 and 0 <= self.zero_flow_max <= .5
                and 0 < self.heat_evidence_age <= 1800 and 0 < self.device_age <= 86400
                and 0 < self.temperature_age <= 86400):
            raise ValueError("Unzulässige Diagnosegrenzen")


@dataclass(frozen=True)
class Finding:
    code: str
    subject: str
    severity: str
    certainty: str
    message: str
    possible_causes: tuple[str,...] = ()
    evidence: tuple[str,...] = ()


def _signal(x, now, value, age):
    return isinstance(x,Signal) and x.is_value(now,value,age)


def _reading(x, now, age, low, high):
    return isinstance(x,Reading) and x.valid(now,age,low,high)


def scope_peers(room, peers, now, age):
    if not isinstance(room.circuit,Circuit) or not room.circuit.valid():
        return (),()
    others = [p for p in peers if p.room != room.room and p.circuit == room.circuit]
    warm={p.room for p in others if _signal(p.delivery,now,True,age)}
    cold={p.room for p in others if _signal(p.delivery,now,False,age)}
    return tuple(sorted(warm-cold)),tuple(sorted(cold-warm))


def evaluate(room: Room, peers, now, limits=Limits()):
    """Findings have explicit evidence and distinguish readings from hypotheses."""
    if not isinstance(now,(int,float)) or not isfinite(now):
        raise ValueError("Ungültige Zeit")
    result=[]
    def add(code, subject, severity, certainty, message, causes=(), evidence=()):
        result.append(Finding(code,subject,severity,certainty,message,tuple(causes),tuple(evidence)))
    t_valid=_reading(room.temperature,now,limits.temperature_age,-40,60)
    if not t_valid:
        add("room_sensor_missing",room.room,"warning","messwertstatus",
            "Raumtemperatur fehlt, ist ungültig oder veraltet; Frost nicht beurteilbar")
    else:
        t=room.temperature.value
        level=("critical" if t<limits.frost_critical else "urgent" if t<limits.frost_urgent
               else "warning" if t<limits.frost_warning else None)
        if level:
            add("frost",room.room,level,"messwert" if room.independent_temperature else "verdacht",
                ("Frostgefahr: " if room.independent_temperature else "Frostverdacht (Thermostat-Näherung): ")
                + f"{t:.1f} °C")
    warm,cold=scope_peers(room,peers,now,limits.heat_evidence_age)
    local_causes=("Ventil klemmt", "Antrieb/Adapter öffnet nicht ausreichend",
                  "Lokaler hydraulischer Fehler oder Absperrung")
    general_causes=local_causes+("Wärmeversorgung oder Heizkreis gestört",)
    context=tuple("Aktuelle Wärmezufuhr belegt: "+p for p in warm)
    context+=tuple("Weitere Wärmezufuhr fehlt: "+p for p in cold)
    if warm:
        supply_note=" Andere Räume am selben Heizkreis erhalten aktuell Wärme; zentrale Störung weniger wahrscheinlich."
    elif cold:
        supply_note=" Weitere Räume am selben Heizkreis ohne nachgewiesene Wärmezufuhr; gemeinsame Ursache prüfen."
    else:
        supply_note=" Keine ausreichenden Vergleichsdaten desselben Heizkreises."
    if room.window_closed is not None and not _signal(room.window_closed,now,True,limits.heat_evidence_age):
        window_ok=False
    else:
        window_ok=True
    stable=(isinstance(room.stable_demand_since,(int,float)) and not isinstance(room.stable_demand_since,bool)
            and isfinite(room.stable_demand_since)
            and limits.response_minutes*60 <= now-room.stable_demand_since <= 24*3600)
    target_ok=_reading(room.target,now,limits.temperature_age,5,35)
    below=t_valid and room.independent_temperature and target_ok and room.temperature.value < room.target.value-.5
    baseline_ok=(t_valid and isinstance(room.baseline,Reading) and stable and
                 room.baseline.valid(now,24*3600,-40,60) and room.baseline.ts >= room.stable_demand_since
                 and room.temperature is not None and room.temperature.ts-room.baseline.ts >= limits.response_minutes*60)
    if window_ok and stable and below and baseline_ok and room.temperature.value-room.baseline.value < limits.minimum_rise:
        add("room_no_expected_warming",room.room,"warning","verdacht",
            "Raum erwärmt sich trotz anhaltender Heizanforderung nicht wie erwartet."+supply_note,
            general_causes+("Zu geringe Heizleistung, Wärmeverluste, offene Fenster oder falsche Messung",),context)
    for d in room.devices:
        if _signal(d.online,now,False,limits.device_age):
            add("device_unreachable",d.entity,"warning","gemeldet","Home Assistant meldet: Thermostat nicht verfügbar",
                ("Funk/Netzwerk unterbrochen","Batterie leer","Gerät oder Integration gestört"))
        elif not _signal(d.online,now,True,limits.device_age):
            add("device_status_unknown",d.entity,"notice","messwertstatus","Erreichbarkeit nicht zuverlässig bekannt")
        if _reading(d.battery_pct,now,limits.device_age,0,100) and d.battery_pct.value<=limits.battery_warning:
            add("battery_low",d.entity,"warning","gemeldet",f"Batterie niedrig: {d.battery_pct.value:.0f} %")
        if _signal(d.command_acknowledged,now,False,limits.heat_evidence_age):
            add("command_not_acknowledged",d.entity,"warning","messwertstatus",
                "Sollwertübertragung nicht bestätigt; Verbindung und Gerät prüfen",
                ("Funk/Netzwerk unterbrochen","Gerät antwortet verspätet","Batterie oder Gerät gestört"))
        if _signal(d.motor_fault,now,True,limits.device_age):
            add("motor_fault_reported",d.entity,"warning","gemeldet","Gerät meldet einen Motorfehler")
        if _signal(d.valve_fault,now,True,limits.device_age):
            add("valve_fault_reported",d.entity,"warning","gemeldet","Gerät meldet einen Ventilfehler")
        if (d.ikea_e2497_code in ("Er1","Er2") and isinstance(d.ikea_e2497_code_ts,(int,float))
                and 0 <= now-d.ikea_e2497_code_ts <= limits.device_age):
            if d.ikea_e2497_code == "Er1":
                add("ikea_installation_reported",d.entity,"warning","gemeldet","IKEA LILJEBAGGE Er1: Montagefehler gemeldet")
            else:
                add("ikea_valve_pin_reported",d.entity,"warning","gemeldet","IKEA LILJEBAGGE Er2: klemmender Ventilstift gemeldet")
        if not (window_ok and stable and _signal(d.online,now,True,limits.device_age)
                and _signal(d.demand,now,True,limits.heat_evidence_age)):
            continue
        persistent=all(isinstance(t,(int,float)) and not isinstance(t,bool) and isfinite(t)
                       and limits.response_minutes*60 <= now-t <= 24*3600
                       for t in (d.stable_demand_since,d.absent_heat_since))
        no_flow=_reading(d.flow_lpm,now,limits.heat_evidence_age,0,1000) and d.flow_lpm.value<=limits.zero_flow_max
        # A temperature sensor can indicate absent heat but not measure flow.
        not_warm=_signal(d.local_delivery,now,False,limits.heat_evidence_age)
        if no_flow and _signal(d.local_delivery,now,True,limits.heat_evidence_age):
            add("conflicting_telemetry",d.entity,"warning","messwertstatus",
                "Durchfluss- und Wärmemeldung widersprechen sich; Messzuordnung prüfen")
            continue
        if no_flow:
            add("flow_measured_low",d.entity,"warning" if persistent else "notice","messwert",
                f"Durchfluss momentan trotz Heizanforderung sehr gering ({d.flow_lpm.value:.2f} l/min)."+supply_note,
                general_causes,context)
        elif not_warm:
            reported=" Thermostat meldet Heizbetrieb." if _signal(d.reported_heating,now,True,limits.heat_evidence_age) else ""
            add("radiator_no_heat_evidence",d.entity,"warning" if persistent else "notice","verdacht",
                "Am Heizkörper keine Wärmezufuhr nachgewiesen."+reported+supply_note, general_causes,context)
    return tuple(result)
