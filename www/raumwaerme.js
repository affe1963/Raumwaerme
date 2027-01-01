/*
 * Raumwärme 0.3.0-dev21 Plus – lokale Home-Assistant-Dashboardkarte
 * Kein externer Dienst. Keine eingebauten Zugangsdaten.
 */
const TAG = "doti-raumwaerme";
const EDITOR = TAG + "-editor";
const WEEK = [
  ["monday", "Montag"], ["tuesday", "Dienstag"], ["wednesday", "Mittwoch"],
  ["thursday", "Donnerstag"], ["friday", "Freitag"],
  ["saturday", "Samstag"], ["sunday", "Sonntag"],
];
const ROLES = [
  ["climate", "Raumthermostat oder Better Thermostat", "climate"],
  ["sensor", "Raumtemperaturfühler", "sensor"],
  ["radiator_left", "Heizkörper links (optional, nur Anzeige)", "climate"],
  ["radiator_right", "Heizkörper rechts (optional, nur Anzeige)", "climate"],
  ["schedule", "Vorhandener Heizzeitplan", "schedule"],
  ["analysis", "Raumwärme-Analyseeinheit (optional)", "sensor"],
  ["comfort", "Heiztemperatur (optionaler Zahlenhelfer)", "input_number"],
  ["setback", "Absenktemperatur (optionaler Zahlenhelfer)", "input_number"],
];
const numeric = (v) => {
  if (typeof v !== "number" && (typeof v !== "string" || !v.trim())) return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};
const missing = (s) => !s || s.state === "unavailable" || s.state === "unknown";
const isEntity = (id, domain) => typeof id === "string" && new RegExp("^" + domain + "\\.[a-z0-9_]+$").test(id);
const temp = (v, unit = "°C") => v === null ? "–" : v.toLocaleString("de-DE", {maximumFractionDigits: 2}) + " " + unit;
const clockPart = (x) => typeof x === "string" && /^([01]\d|2[0-3]):[0-5]\d(?::00)?$/.test(x) ? x.slice(0, 5) : "";
const clone = (x) => JSON.parse(JSON.stringify(x));
function readings(state, fallbackUnit) {
  const a = state?.attributes ?? {};
  return {
    value: missing(state) ? null : numeric(a.temperature),
    step: numeric(a.target_temp_step) ?? 0.5,
    lo: numeric(a.min_temp), hi: numeric(a.max_temp),
    unit: a.temperature_unit ?? fallbackUnit ?? "°C",
  };
}
// The analysis publishes its selected, validated temperature in °C. Do not
// silently substitute an old physical sensor value, or use a setpoint as an
// actual temperature. Keep the explicit direct display for pre-source helpers.
function overviewReading(config, analysis, sensor, climate, fallbackUnit) {
  const attr = analysis?.attributes ?? {};
  if (config.analysis) {
    if (missing(analysis) || attr.raumwaerme_analysis !== true)
      return {value:null, unit:"°C", label:"Raumtemperatur", source:"Raumwärme-Analyse nicht verfügbar"};
    if (Object.hasOwn(attr, "indoor_source") || Object.hasOwn(attr, "temperature_source_mode")) {
      const val = numeric(attr.indoor_temperature);
      const valid = val !== null && val >= -10 && val <= 55;
      const fallback = (attr.temperature_source_mode === "auto_external" && attr.indoor_source === "thermostats") ||
        (attr.temperature_source_mode === "auto_thermostats" && attr.indoor_source === "external");
      const suffix = fallback ? " · Ersatzquelle aktiv" : "";
      if (valid && attr.indoor_source === "external" && attr.indoor_quality === "external")
        return {value:val, unit:"°C", label:"Raumtemperatur", source:"Raumfühler"+suffix};
      if (valid && attr.indoor_source === "thermostats" && ["approximate","limited"].includes(attr.indoor_quality))
        return {value:val, unit:"°C", label:"Raumtemperatur (Näherung)",
          source:(attr.indoor_quality === "limited" ? "Thermostat-Istwerte · eingeschränkt" : "Thermostat-Istwerte")+suffix};
      return {value:null, unit:"°C", label:"Raumtemperatur", source:"Keine gültige Raumtemperaturquelle"};
    }
  }
  const direct = config.sensor ? sensor : climate;
  const value = missing(direct) ? null : numeric(config.sensor ? direct.state : direct.attributes?.current_temperature);
  const unit = config.sensor ? sensor?.attributes?.unit_of_measurement ?? fallbackUnit : readings(climate,fallbackUnit).unit;
  const label = config.sensor ? "Gemessene Raumtemperatur" : "Thermostat-Isttemperatur (Näherung)";
  let source = direct?.attributes?.friendly_name ?? (config.sensor ? "Raumfühler" : "Thermostat");
  if (config.analysis) source += " · direkte Anzeige (ältere Analyse)";
  if (value === null) source = "Keine aktuelle direkte Messung";
  return {value,unit,label,source};
}
function synchronizationStatus(config, analysis) {
  if (!config.analysis) return null;
  const a = analysis?.attributes ?? {};
  if (missing(analysis) || a.raumwaerme_analysis !== true || typeof a.sync_enabled !== "boolean")
    return "Nicht verfügbar";
  if (!a.sync_enabled) return "Aus · nur Beobachtung";
  return "Ein · " + (typeof a.sync_status === "string" && a.sync_status.trim() ? a.sync_status : "Status nicht gemeldet");
}
const DIAGNOSTIC_KEYS = ["radiator_left", "radiator_right"];
const validControl = cfg => !!cfg && isEntity(cfg.climate, "climate") &&
  !DIAGNOSTIC_KEYS.some(key => cfg[key] === cfg.climate);
function diagnosticReading(st, fallbackUnit) {
  const a = readings(st, fallbackUnit);
  const known = missing(st) ? null : numeric(st.attributes?.current_temperature);
  const labels = {heating:"Heizbetrieb", cooling:"Kühlbetrieb", idle:"Ruhezustand", off:"Aus"};
  const reported = missing(st) ? "Nicht verfügbar" : (labels[st.attributes?.hvac_action] ?? "Nicht gemeldet");
  const target = st?.state === "heat_cool" && !missing(st) ?
    "Heizen " + temp(numeric(st.attributes?.target_temp_low),a.unit) +
    " / Kühlen " + temp(numeric(st.attributes?.target_temp_high),a.unit) : temp(a.value,a.unit);
  return {actual:temp(known,a.unit), target, reported};
}
function canAdjust(st) {
  const a = st?.attributes ?? {};
  const c = readings(st);
  return st?.state === "heat" && !!(Number(a.supported_features) & 1)
    && c.value !== null && c.step > 0 && c.lo !== null && c.hi !== null
    && c.lo < c.hi;
}
function stepTarget(c, direction) {
  const adjusted = Math.min(c.hi, Math.max(c.lo, c.value + direction * c.step));
  return Number(adjusted.toFixed(5));
}
function normalizeSchedule(item) {
  if (!item || typeof item.id !== "string" || typeof item.name !== "string")
    throw new Error("Dieser Zeitplan konnte nicht eindeutig geladen werden.");
  const out = {id: item.id, name: item.name, ...(item.icon ? {icon: item.icon} : {})};
  for (const [k] of WEEK) {
    if (item[k] !== undefined && !Array.isArray(item[k])) throw new Error("Zeitplanformat unbekannt.");
    out[k] = clone(item[k] ?? []);
  }
  return out;
}
function supportsSimpleSchedule(item) {
  return WEEK.every(([k]) => item[k].length <= 1 && item[k].every(
    (b) => b && clockPart(b.from) && clockPart(b.to) && b.from.slice(0, 5) < b.to.slice(0, 5)
    && Object.keys(b).every(key => ["from", "to", "data"].includes(key))
  ));
}
function changedSchedule(item, rows) {
  const payload = {name: item.name, ...(item.icon ? {icon: item.icon} : {})};
  for (const [k, label] of WEEK) {
    const {enabled, from, to} = rows[k];
    if (!enabled) {
      if (Object.keys(item[k][0]?.data ?? {}).length)
        throw new Error(label + ": Dieser Block enthält Zusatzdaten. Bitte in den Home-Assistant-Helfern bearbeiten.");
      payload[k] = [];
      continue;
    }
    if (!clockPart(from) || !clockPart(to) || from >= to)
      throw new Error(label + ": Die Endzeit muss nach der Startzeit liegen.");
    payload[k] = [{...item[k][0], from: from + ":00", to: to + ":00"}];
  }
  return payload;
}
function sameSchedule(a, b) {
  const canonical = (v) => Array.isArray(v) ? v.map(canonical) :
    (v !== null && typeof v === "object" ?
      Object.fromEntries(Object.keys(v).sort().map(k => [k, canonical(v[k])])) : v);
  return JSON.stringify(canonical(a)) === JSON.stringify(canonical(b));
}
const styles = `
:host{display:block;color:var(--primary-text-color,#17253a);font:inherit}
ha-card{overflow:hidden;padding:18px;display:block}
*{box-sizing:border-box}h2,h3,p{margin:0}h2{font-size:clamp(23px,5vw,32px);line-height:1.15}
h3{font-size:18px;margin-bottom:8px}.subtitle,.hint{color:var(--secondary-text-color,#526174);line-height:1.45}
.title-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.mold-shield{color:#1976d2;display:inline-flex;align-items:center;gap:3px}.mold-alert{color:var(--error-color,#b3261e);font-weight:bold}.mold-status{margin:8px 0;font-size:14px;overflow-wrap:anywhere}
.subtitle{margin-top:4px}.hint{font-size:14px}
.stats{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin:17px 0}
.stat{border-radius:13px;border:1px solid var(--divider-color,#d7e1eb);padding:11px;min-width:0}
.stat label{display:block;font-size:14px}.stat output{display:block;font-size:clamp(22px,6vw,32px);font-weight:730}
.row{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.phase{background:var(--secondary-background-color,#eef4fb);border:1px solid var(--divider-color,#d7e1eb);border-radius:14px;padding:8px 11px;font-weight:650}
.target-panel{border:2px solid var(--primary-color,#234d86);border-radius:16px;padding:14px;margin:12px 0 16px}
.target-panel h3{margin:0 0 10px}.target-value{display:block;font-size:clamp(28px,7vw,38px);font-weight:750;text-align:center;white-space:nowrap;line-height:1.2}
.controls{display:grid;grid-template-columns:52px minmax(0,1fr) 52px;align-items:center;gap:8px;margin:8px 0}.controls>div{text-align:center}.controls button{min-width:0;width:52px;min-height:52px;font-size:26px}
.target-panel .hint{text-align:center}.stats{margin:12px 0 8px}
.diagnostic-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,160px),1fr));gap:8px;margin:12px 0}
.diagnostic{border:1px solid var(--divider-color,#d7e1eb);border-radius:11px;padding:10px;min-width:0;font-size:13px;overflow-wrap:anywhere}
.diagnostic strong,.diagnostic span{display:block}.diagnostic-values{margin:5px 0;font-weight:650;font-size:16px}
.diagnostic-note{font-size:12px;color:var(--secondary-text-color,#526174)}
.analysis{margin:12px 0;padding:12px;border:1px solid var(--divider-color,#d7e1eb);border-radius:12px}
.analysis dl{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.3fr);gap:8px;margin:0;font-size:14px}.analysis dd{margin:0;text-align:right;font-weight:650;overflow-wrap:anywhere}.analysis pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;font-size:12px;margin:6px 0}
.fault-overview{margin:12px 0;padding:12px;border:1px solid var(--divider-color,#d7e1eb);border-radius:12px;overflow-wrap:anywhere}
.fault-overview[data-severity="critical"],.fault-overview[data-severity="urgent"]{border:2px solid var(--error-color,#b3261e)}
.fault-overview[data-severity="warning"]{border:2px solid var(--warning-color,#986600)}
#a-fault-summary{font-weight:650;line-height:1.45}#a-fault-list{padding-left:20px;margin:6px 0 12px;font-size:14px;line-height:1.4}#a-fault-list li{margin:6px 0}
#a-fault-coverage{margin-top:8px}.fault-overview details{margin-top:8px;padding-top:0}
input,button{font:inherit;color:inherit}button{min-height:44px;background:var(--card-background-color,#fff);border:1px solid var(--divider-color,#a9bacc);border-radius:10px;cursor:pointer;padding:7px 12px;font-weight:650}
button.primary{background:var(--primary-color,#234d86);color:var(--text-primary-color,#fff);border-color:transparent}
button:disabled,input:disabled{opacity:.55;cursor:default}
button:focus-visible,input:focus-visible,summary:focus-visible{outline:2px solid var(--primary-color,#234d86);outline-offset:3px}
#status,#plan-status,#preset-status{min-height:1em;margin-top:8px;font-size:14px}
details{border-top:1px solid var(--divider-color,#d7e1eb);margin-top:16px;padding-top:12px}
summary{cursor:pointer;min-height:44px;font-weight:650;display:list-item;padding:8px 0}
.day{display:grid;grid-template-columns:minmax(5em,1fr) repeat(2,minmax(70px,1fr));align-items:center;gap:6px;margin:8px 0}
.day label{display:flex;align-items:center;gap:4px;font-size:14px}.day input[type=checkbox]{width:18px;height:18px;margin:0}
.day input[type=time],input[type=number]{min-height:42px;width:100%;min-width:0;padding:4px;border:1px solid var(--divider-color,#a9bacc);border-radius:8px;background:var(--card-background-color,#fff);color-scheme:light dark}
[hidden]{display:none!important}.presets{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin:8px 0}.preset label{display:block}
`;
class RoomHeatCard extends HTMLElement {
  static getConfigElement() { return document.createElement(EDITOR); }
  static getStubConfig() { return {title: "Wohnzimmer"}; }
  setConfig(config) {
    this.config = {...config};
    this.snapshot = null;
    this.generation = (this.generation ?? 0) + 1;
    this.busy = false;
    this.planBusy = false;
    this.presetBusy = false;
    this.presetDirty = false;
    this.attachShadowIfNeeded();
    this.draw();
    this.refresh();
  }
  attachShadowIfNeeded() { if (!this.shadowRoot) this.attachShadow({mode: "open"}); }
  set hass(value) { this._hass = value; this.refresh(); }
  getCardSize() { return 5; }
  q(s) { return this.shadowRoot.querySelector(s); }
  state(key) { return this._hass?.states?.[this.config?.[key]]; }
  unit() { return this._hass?.config?.unit_system?.temperature ?? "°C"; }
  draw() {
    this.shadowRoot.innerHTML = `<style>${styles}</style><ha-card>
      <div class="title-row"><h2 id="title"></h2><span id="mold-shield" class="mold-shield" hidden role="img" aria-label="Schimmelüberwachung eingeschaltet"><ha-icon icon="mdi:shield-outline"></ha-icon><span id="mold-alert" class="mold-alert" hidden aria-hidden="true">!</span></span></div><p class="subtitle" id="source"></p>
      <section id="schedule-preview" class="mold-status" hidden><strong id="schedule-title">Wochenheizplan · Vorschau</strong><p id="book-name" style="overflow-wrap:anywhere"></p><p id="book-return" class="hint" style="overflow-wrap:anywhere"></p><p id="schedule-phase" role="status"></p><p id="schedule-next" class="hint"></p><p id="schedule-control-hint" class="hint">Keine Heizsteuerung aktiv.</p></section>
      <section id="calendar-preview" class="mold-status" hidden><strong>Kalender · Vorschau</strong><p id="calendar-message" role="status"></p><p id="calendar-fallback" class="hint"></p><p class="hint">Nur Vorschau; keine Heizbefehle durch den Kalender.</p></section>
      <details id="mold-details" class="mold-status" hidden>
        <summary id="mold-summary">Schimmelschutz</summary>
        <p id="mold-message" role="status"></p><p id="mold-reading" class="hint"></p>
        <p class="hint">Nur Überwachung, keine Heizaktion. Das Schild bedeutet eingeschaltete Überwachung, keine Schimmelfreiheit.</p>
      </details>
      <div class="stat" style="margin-top:12px"><label id="actual-label">Raumtemperatur</label><output id="actual">–</output></div>
      <section class="target-panel" id="target-panel" aria-label="Raumtemperatur ändern">
        <h3>Raumtemperatur ändern</h3>
        <div class="controls">
          <button id="minus" type="button" aria-label="Solltemperatur senken">−</button>
          <div><p class="hint">Solltemperatur</p><output id="target" class="target-value">–</output></div>
          <button id="plus" type="button" aria-label="Solltemperatur erhöhen">+</button>
        </div>
        <p class="hint">Manueller Sollwert; der vorhandene Zeitplan kann ihn beim nächsten Wechsel überschreiben.</p>
        <p id="status" role="status"></p>
      </section>
      <div class="row"><span id="phase" class="phase">Kein Zeitplan gewählt</span><span id="next" class="hint"></span></div>
      <section id="diagnostics" hidden aria-label="Heizkörperdiagnose">
        <h3>Heizkörper · Zusatzinformationen</h3>
        <div class="diagnostic-list">
          ${DIAGNOSTIC_KEYS.map((key,i)=>`<div class="diagnostic" id="${key}" hidden>
            <strong>${i===0?"Links":"Rechts"}</strong><span class="diagnostic-note" data-name>–</span>
            <span class="diagnostic-values">Ist: <span style="display:inline" data-actual>–</span> · Soll: <span style="display:inline" data-target>–</span></span>
            <span class="diagnostic-note">Vom Thermostat gemeldet: <span style="display:inline" data-action>–</span></span>
          </div>`).join("")}
        </div><p class="diagnostic-note" id="diag-mapping">Einbauort in der Kartenkonfiguration zuordnen. Kein Nachweis der tatsächlichen Wärme oder Ventilstellung.</p>
      </section>
      <section class="analysis" id="analysis" hidden>
        <h3>Heizungsanalyse · Beobachtung</h3>
        <dl><dt>Messstatus</dt><dd id="a-status">–</dd>
        <dt>Verwendete Raumtemperatur</dt><dd id="a-indoor">–</dd>
        <dt>Temperaturquelle</dt><dd id="a-source">–</dd>
        <dt>Sollwert-Synchronisierung</dt><dd id="a-sync" role="status">–</dd>
        <dt>Raumfühler / Thermostate</dt><dd id="a-compare">–</dd>
        <dt>Außentemperatur</dt><dd id="a-outside">–</dd>
        <dt>Letzte Aufheizdauer</dt><dd id="a-last">–</dd>
        <dt>Bestätigte Schätzung</dt><dd id="a-estimate">–</dd>
        <dt>Erfasste Heizzyklen</dt><dd id="a-count">–</dd>
        <dt>Bestätigte Messungen</dt><dd id="a-confirmed">–</dd>
        <dt>Letzte Abkühlung</dt><dd id="a-cool">–</dd></dl>
        <p id="a-warning" class="hint" role="status" hidden></p>
        <details id="a-devices" hidden><summary>Thermostate und Messquellen</summary>
          <pre id="a-device-list"></pre></details>
      </section>
      <section class="fault-overview" id="a-faults" hidden aria-labelledby="a-fault-title">
        <h3 id="a-fault-title">Heizungsüberwachung</h3>
        <p id="a-fault-summary" role="status"></p>
        <details id="a-fault-details">
          <summary>Hinweise und Prüfgrenzen</summary>
          <ul id="a-fault-list" hidden></ul>
          <p class="hint" id="a-fault-response"></p>
          <p class="hint" id="a-fault-coverage"></p>
        </details>
      </section>
      <details id="weekentry" hidden>
        <summary style="cursor:pointer;padding:14px 0;font-weight:bold">Heizzeiten · Wochenplan öffnen</summary>
        <p>Bitte zuerst den Raum auswählen. Speichern und Aktivieren sind getrennt.</p>
      </details>
      <details id="setup" hidden>
        <summary>Separate Home-Assistant-Zeitplanhelfer bearbeiten</summary>
        <div id="presets" hidden>
          <h3>Temperaturen für den Zeitplan</h3>
          <p class="hint">Nur wirksam, wenn die Heizungsautomatik diese beiden Helfer verwendet.</p>
          <div class="presets">
            <div class="preset"><label for="comfort">Heizen</label><input id="comfort" type="number" step="0.5" required></div>
            <div class="preset"><label for="setback">Absenken</label><input id="setback" type="number" step="0.5" required></div>
          </div>
          <button type="button" id="save-presets" class="primary">Temperaturen speichern</button>
          <p id="preset-status" role="status"></p>
        </div>
        <h3 style="margin-top:12px">Heizzeiten</h3>
        <p class="hint">Ein Heizblock pro Tag. Ohne Block gilt die Absenkung.</p>
        <button type="button" id="load">Zeitplan laden</button>
        <form id="plan" hidden>
          <div id="days"></div>
          <button type="submit" class="primary">Heizzeiten speichern</button>
        </form>
        <p id="plan-status" role="status"></p>
      </details>
    </ha-card>`;
    this.q("#title").textContent = this.config.title || "Raumwärme";
    this.q("#minus").onclick = () => this.setTarget(-1);
    this.q("#plus").onclick = () => this.setTarget(1);
    this.q("#load").onclick = () => this.loadSchedule();
    this.q("#plan").onsubmit = (e) => { e.preventDefault(); this.saveSchedule(); };
    this.q("#save-presets").onclick = () => this.savePresets();
    for (const k of ["comfort", "setback"]) this.q("#" + k).oninput = () => {this.presetDirty = true;};
  }
  refresh() {
    if (!this.config || !this.shadowRoot?.querySelector("#phase")) return;
    const c = this.state("climate"), s = this.state("sensor"), sc = this.state("schedule");
    const a = readings(c, this.unit());
    const an = this.state("analysis"), attr = missing(an) ? {} : (an.attributes ?? {});
    const overview = overviewReading(this.config,an,s,c,this.unit());
    this.q("#actual-label").textContent = overview.label;
    this.q("#actual").textContent = temp(overview.value,overview.unit);
    this.q("#source").textContent = overview.source;
    this.q("#target").textContent = temp(a.value, a.unit);
    // In a multi-radiator observation-only card, do not offer a fake room controller.
    this.q("#target-panel").hidden = !!this.config.analysis && !this.config.climate;
    this.q("#phase").textContent = sc?.state === "on" ? "Heizzeit" : sc?.state === "off" ? "Absenkzeit" :
      (this.config.schedule ? "Zeitplan nicht verfügbar" : "Kein Zeitplan gewählt");
    const next = sc?.attributes?.next_event ? new Date(sc.attributes.next_event) : null;
    this.q("#next").textContent = next && Number.isFinite(next.valueOf()) ?
      "Nächster Wechsel: " + new Intl.DateTimeFormat("de-DE", {
        weekday: "short", hour: "2-digit", minute: "2-digit",
        ...(this._hass.config?.time_zone ? {timeZone: this._hass.config.time_zone} : {})
      }).format(next) : "";
    this.q("#diagnostics").hidden = !DIAGNOSTIC_KEYS.some(key => this.config[key]);
    for (const key of DIAGNOSTIC_KEYS) {
      const box = this.q("#"+key), id=this.config[key], state=this.state(key);
      box.hidden = !id;
      const duplicate = DIAGNOSTIC_KEYS.some(other=>other!==key && this.config[other]===id);
      const invalid = !isEntity(id,"climate") || id===this.config.climate || duplicate;
      box.querySelector("[data-name]").textContent = invalid ? "Zuordnung prüfen" : (state?.attributes?.friendly_name ?? id);
      const diag=diagnosticReading(invalid?null:state,this.unit());
      for (const attr of ["actual","target","action"]) box.querySelector("[data-"+attr+"]").textContent=diag[attr==="action"?"reported":attr];
    }
    const allowed = validControl(this.config) && canAdjust(c) && !this.busy;
    this.q("#minus").disabled = !allowed || a.value <= a.lo;
    this.q("#plus").disabled = !allowed || a.value >= a.hi;
    if (!this.busy && !this.q("#status").dataset.user) {
      this.q("#status").textContent = !this.config.climate ? "Noch kein Thermostat gewählt." :
         !validControl(this.config) ? "Raumregelung und Diagnosegeräte getrennt auswählen." : missing(c) ? "Thermostat gerade nicht erreichbar." : c.state !== "heat" ?
        "Thermostat zuerst in Home Assistant auf „Heizen“ stellen." : !canAdjust(c) ?
        "Dieses Gerät bietet keinen einzelnen einstellbaren Heiz-Sollwert." : "";
    }
    this.q("#analysis").hidden = !this.config.analysis;
    const fmt = (val, unit) => numeric(val) === null ? "–" : temp(numeric(val),unit);
    this.q("#a-status").textContent = missing(an) ? "Nicht verfügbar" : an.state;
    const selectedSource = Object.hasOwn(attr,"indoor_source") || Object.hasOwn(attr,"temperature_source_mode");
    this.q("#a-indoor").textContent = fmt(selectedSource ? overview.value : attr.indoor_temperature,"°C");
    this.q("#a-source").textContent = selectedSource && overview.value === null ? "Keine gültige Quelle" :
      ({external:"Raumfühler",thermostats:"Thermostat-Istwerte (Näherung)",none:"Keine gültige Quelle"})[attr.indoor_source] ?? "–";
    this.q("#a-sync").textContent = synchronizationStatus(this.config,an) ?? "–";
    this.q("#a-compare").textContent = fmt(attr.external_indoor_temperature,"°C") + " / " + fmt(attr.thermostat_indoor_temperature,"°C");
    const warning = [attr.indoor_warning,attr.climate_warning].filter(v=>typeof v==="string" && v).join(" · ");
    this.q("#a-warning").hidden = !warning;
    this.q("#a-warning").textContent = warning;
    const devices = Array.isArray(attr.thermostat_diagnostics) ? attr.thermostat_diagnostics : [];
    this.q("#a-devices").hidden = !devices.length;
    this.q("#a-device-list").textContent =
      (Array.isArray(attr.indoor_source_entities) ? "Raumquelle: " + attr.indoor_source_entities.join(", ") + "\n\n" : "") +
      devices.map(d => {
        const mode = ({heat:"Heizen",heat_cool:"Heizen/Kühlen",cool:"Kühlen",off:"Aus"})[d.mode] ?? d.mode;
        return [d.entity_id, mode, "Ist: " + fmt(d.actual,"°C"), "Heizgrenze: " + fmt(d.heat_target,"°C"),
          ...(d.mode==="heat_cool" ? ["Kühlgrenze: " + fmt(d.cool_target,"°C")] : []),
          "Aktivität: " + (({heating:"Heizen",cooling:"Kühlen",idle:"Ruhe"})[d.action] ?? "Nicht eindeutig"),
          d.error, d.actual_error].filter(Boolean).join(" · ");
      }).join("\n\n");
    this.updateFaults(an);
    this.updateMold(an);
    this.updateSchedule(an);
    this.updateCalendar(an);
    this.q("#a-outside").textContent = fmt(attr.outdoor_temperature,"°C");
    this.q("#a-last").textContent = fmt(attr.last_heat_minutes,"min");
    this.q("#a-estimate").textContent = fmt(attr.estimated_heat_minutes,"min");
    this.q("#a-count").textContent = numeric(attr.heat_cycles) === null ? "–" : String(attr.heat_cycles);
    this.q("#a-confirmed").textContent = numeric(attr.verified_heat_cycles) === null ? "–" : String(attr.verified_heat_cycles);
    this.q("#a-cool").textContent = fmt(attr.last_cooling_rate,"°C/h");
    const admin = this._hass?.user?.is_admin === true;
    const both = this.config.comfort && this.config.setback && this.config.comfort !== this.config.setback;
    const week=this.q("#weekentry");
    week.hidden=!admin;
    week.ontoggle=()=>{
      if(!week.open||!this._hass?.user?.is_admin||week.querySelector("raumwaerme-wochenplan"))return;
      const card=document.createElement("raumwaerme-wochenplan");
      card.setConfig({selectRoom:true});card.hass=this._hass;week.append(card);
    };
    this.q("#setup").hidden = !admin || !(this.config.schedule || both);
    this.q("#presets").hidden = !both;
    this.q("#load").disabled = !admin || !this.config.schedule || this.planBusy;
    this.q("#plan button").disabled = !admin || this.planBusy;
    this.q("#save-presets").disabled = !admin || !both || this.presetBusy ||
      ["comfort", "setback"].some(k => missing(this.state(k)) || numeric(this.state(k).state) === null);
    for (const k of ["comfort", "setback"]) {
      const field = this.q("#" + k), st = this.state(k);
      field.disabled = !admin || this.presetBusy || missing(st);
      if (!missing(st)) {
        field.min = st.attributes.min; field.max = st.attributes.max; field.step = st.attributes.step;
        if (!this.presetDirty) field.value = st.state;
      }
    }
  }
  updateCalendar(analysis) {
    const a=missing(analysis)?{}:(analysis.attributes??{});
    const enabled=a.raumwaerme_analysis===true && a.calendar_preview_enabled===true;
    this.q("#calendar-preview").hidden=!enabled;
    const label=a.calendar_preview_status;
    const program=typeof a.calendar_preview_program==="string" ? a.calendar_preview_program : "";
    const messages={weekly:"Kein zugeordnetes Kalenderprogramm aktiv.",
      conflict:"Konflikt: unterschiedliche Programme gleichzeitig.",
      scope_conflict:"Kalenderzuordnung zu Standort oder Person widersprüchlich.",
      unavailable:"Kalender nicht vollständig verfügbar; keine Abwesenheit abgeleitet.",
      invalid:"Kalendereinstellungen prüfen.",not_configured:"Kein Kalender zugeordnet."};
    this.q("#calendar-message").textContent=enabled ? (label==="block" && program ? "Kalenderprogramm: "+program : (messages[label]??"Kalenderdaten prüfen.")+(label==="unavailable" && a.calendar_preview_conflict===true ? " Zusätzlich Konflikt in verfügbaren Daten." : "")) : "";
    this.q("#calendar-fallback").textContent=enabled ? (a.calendar_weekly_available===true ?
      (label==="weekly" ? "Regulärer Wochenplan." : "Wochenplan bleibt separat sichtbar und unverändert.") :
      "Kein gültiger Wochenplan eingerichtet.") : "";
  }
  updateSchedule(analysis) {
    const a=missing(analysis)?{}:(analysis.attributes??{});
    const section=this.q("#schedule-preview");
    const enabled=a.raumwaerme_analysis===true && a.schedule_preview_enabled===true;
    section.hidden=!enabled;
    const target=numeric(a.schedule_target);
    const valid=enabled && a.schedule_status==="preview" && target!==null;
    this.q("#schedule-phase").textContent=valid ? (a.schedule_phase==="comfort"?"Komfort":"Absenkung")+" · "+temp(target,"°C") : (enabled?"Heizplan prüfen":"");
    this.q("#book-name").textContent=valid && typeof a.schedule_name==="string" ? a.schedule_name : "";
    const end=typeof a.schedule_return_at==="string" ? Date.parse(a.schedule_return_at) : NaN;
    const left=Math.ceil((end-Date.now())/60000);
    let note="";
    if(valid && Number.isFinite(end) && left>0 && typeof a.schedule_return_name==="string"){
      const when=new Intl.DateTimeFormat("de-DE",{timeZone:"Europe/Berlin",day:"2-digit",
        month:"2-digit",year:"numeric",hour:"2-digit",minute:"2-digit"}).format(end);
      note="Befristet · "+a.schedule_temporary_name+" · Rückkehr zu "+a.schedule_return_name+
        " am "+when+" Uhr · noch "+Math.floor(left/1440)+" Tage "+Math.floor(left%1440/60)+" h "+left%60+" min";
    }
    this.q("#book-return").textContent=note;
    const armed=valid && a.schedule_control_enabled===true;
    this.q("#schedule-title").textContent=armed?"Wochenheizplan · Zeitsteuerung":"Wochenheizplan · Vorschau";
    this.q("#schedule-control-hint").textContent=armed?"Geplante Sollwerte, keine physische Ventilbestätigung.":"Keine Heizsteuerung aktiv.";
    if (armed) {
      this.q("#schedule-phase").textContent += a.schedule_control_fault ? " · Steuerung pausiert" : " · Zeitsteuerung aktiv";
      if (typeof a.schedule_control_status==="string") this.q("#schedule-phase").textContent += " · "+a.schedule_control_status;
    }
    const next=valid && typeof a.schedule_next==="string"?new Date(a.schedule_next):null;
    this.q("#schedule-next").textContent=next && Number.isFinite(next.getTime()) ? "Nächster Wechsel: "+new Intl.DateTimeFormat("de-DE",{timeZone:"Europe/Berlin",weekday:"short",hour:"2-digit",minute:"2-digit",timeZoneName:"short"}).format(next) : (valid?"Kein geplanter Phasenwechsel":"");
  }
  updateMold(analysis) {
    const a=missing(analysis)?{}:(analysis.attributes??{});
    const enabled=!!this.config.analysis && a.raumwaerme_analysis===true && a.mold_enabled===true;
    const warning=enabled && (a.mold_status==="warning" || a.mold_status==="unresolved" || a.mold_previous_warning_unresolved===true);
    const shield=this.q("#mold-shield");
    shield.hidden=!enabled;
    shield.setAttribute?.("aria-label", warning ? "Schimmelüberwachung: Warnung" :
      (a.mold_status==="data_missing" ? "Schimmelüberwachung: Messwerte fehlen" : "Schimmelüberwachung eingeschaltet"));
    this.q("#mold-alert").hidden=!warning;
    this.q("#mold-details").hidden=!enabled;
    this.q("#mold-summary").textContent=warning?"Schimmelschutz · Warnung":
      a.mold_status==="data_missing"?"Schimmelschutz · Messwerte prüfen":"Schimmelschutz · Überwachung";
    const pairText=p=>Array.isArray(p)&&p.length===2&&Number.isFinite(p[0])&&Number.isFinite(p[1])?
      temp(p[0],"°C")+" / "+temp(p[1],"%"):"keine gültigen Werte";
    this.q("#mold-message").textContent=enabled && typeof a.mold_message==="string" ? a.mold_message + (a.mold_outdoor_label ? " · "+a.mold_outdoor_label : "") +
      (Array.isArray(a.mold_local_pair) || Array.isArray(a.mold_weather_pair) ?
        " · Lokal: "+pairText(a.mold_local_pair)+" · Wetterdienst: "+pairText(a.mold_weather_pair) : "") : "";
    if(enabled){
      const trend=a.mold_trend;
      const detail=[];
      if(a.mold_point)detail.push("Kältester Punkt: "+a.mold_point+" ("+({fixed:"feste Abkühlung",measured:"gemessen",interpolated:"interpoliert",extrapolated:"außerhalb des Messbereichs",provisional:"vorläufig"}[a.mold_wall_quality]||"geschätzt")+")");
      if(Number.isFinite(trend?.events))detail.push("Feuchtespitzen: "+trend.events+(Number.isFinite(trend.typical_minutes)?" · typische Erholung "+Math.round(trend.typical_minutes)+" min":" · Lernphase"));
      if(trend?.slow)detail.push("Abtrocknung dauert ungewöhnlich lange");
      else if(trend?.spike)detail.push(trend.kind==="gradual"?"Langsamer Feuchteanstieg":"Schneller Feuchteanstieg");
      if(a.mold_missing_sources?.length)detail.push("Fehlend oder veraltet: "+a.mold_missing_sources.join(", "));
      if(detail.length)this.q("#mold-message").textContent+=" · "+detail.join(" · ");
    }
    const rw=numeric(a.mold_wall_rh), wall=numeric(a.mold_wall_temperature);
    const wt=a.mold_wall_quality==="measured"?"gemessen":"geschätzt";
    this.q("#mold-reading").textContent=enabled && rw!==null && wall!==null ?
      "Berechnete Oberflächenfeuchte: "+temp(rw,"%")+" · Wandtemperatur: "+temp(wall,"°C")+" ("+wt+")"+
      (a.mold_status==="warning" && ["outside_not_drier","not_drier"].includes(a.mold_ventilation) ? " · Außenluft nicht trockener; Lüftung nicht als wirksam bestätigt." : "") : "";
  }
  updateFaults(state) {
    const section = this.q("#a-faults"), attr = state?.attributes ?? {};
    const supported = this.config.analysis && !missing(state) && Array.isArray(attr.fault_findings);
    section.hidden = !supported;
    // Unavailable/older analysis helpers must not imply everything is okay.
    if (!supported) return;
    const level = {critical:"Kritisch",urgent:"Dringend",warning:"Warnung",notice:"Hinweis"};
    const rank = {critical:0,urgent:1,warning:2,notice:3};
    const findings = attr.fault_findings.filter(f => f && typeof f.message==="string" && Object.hasOwn(level,f.severity))
      .sort((a,b)=>rank[a.severity]-rank[b.severity]);
    const first = findings[0];
    const summary = first ? level[first.severity]+": "+first.message+
      (findings.length>1 ? " · "+(findings.length-1)+" weitere" : "") :
      "Keine Auffälligkeit bei den überwachten Daten erkannt.";
    const el = this.q("#a-fault-summary");
    if (el.textContent !== summary) el.textContent = summary;
    section.dataset.severity = first?.severity ?? "none";
    const list = this.q("#a-fault-list");
    const rows = findings.map(f => {
      const certainty = ({verdacht:"Verdacht – nicht bestätigt",messwert:"Messwert",gemeldet:"Von HA/Gerät gemeldet",
        messwertstatus:"Messwertstatus"})[f.certainty] ?? "Hinweis";
      const names = [f.subject, f.message, certainty].filter(v=>typeof v==="string" && v);
      if (Array.isArray(f.possible_causes) && f.possible_causes.length)
        names.push("Mögliche Ursachen: "+f.possible_causes.filter(v=>typeof v==="string").join(", "));
      return level[f.severity]+": "+names.join(" · ");
    });
    const signature = JSON.stringify(rows);
    if (list.dataset.signature !== signature) {
      list.replaceChildren(...rows.map(row=>{
        const item = document.createElement("li"); item.textContent=row; return item;
      }));
      list.dataset.signature = signature;
    }
    list.hidden = !rows.length;
    this.q("#a-fault-response").textContent = typeof attr.fault_response_status==="string" ? attr.fault_response_status : "";
    this.q("#a-fault-coverage").textContent = typeof attr.fault_coverage==="string" ? attr.fault_coverage : "";
  }
  async setTarget(direction) {
    const before = this.state("climate");
    if (this.busy || !validControl(this.config) || !canAdjust(before)) return;
    const generation = this.generation;
    const a = readings(before, this.unit()), next = stepTarget(a, direction);
    if (next === a.value) return;
    this.busy = true;
    const status = this.q("#status"); status.dataset.user = "1";
    status.textContent = "Sollwert wird gesendet …";
    this.refresh();
    try {
      await this._hass.callService("climate", "set_temperature", {temperature: next}, {entity_id: this.config.climate});
      status.textContent = "Sollwert gesendet. Ob der Heizkörper warm wird, zeigt die Anzeige nicht.";
    } catch { status.textContent = "Sollwert konnte nicht gesetzt werden. Verbindung und Berechtigung prüfen."; }
    finally { if (this.generation === generation) { this.busy = false; this.refresh(); } }
  }
  async getSchedule() {
    if (this._hass?.user?.is_admin !== true || !isEntity(this.config.schedule, "schedule"))
      throw new Error("Zum Bearbeiten brauchst du ein Admin-Konto und einen Zeitplan-Helfer.");
    const id = this.config.schedule;
    const [entity, items] = await Promise.all([
      this._hass.callWS({type:"config/entity_registry/get", entity_id:id}),
      this._hass.callWS({type:"schedule/list"})
    ]);
    if (entity.entity_id !== id || entity.platform !== "schedule" || typeof entity.unique_id !== "string")
      throw new Error("Der Zeitplan ließ sich nicht eindeutig zuordnen.");
    const item = items.find(x => x.id === entity.unique_id);
    if (!item) throw new Error("Nur Zeitpläne, die als Helfer angelegt wurden, sind hier bearbeitbar.");
    return normalizeSchedule(item);
  }
  async loadSchedule() {
    if (this.planBusy) return;
    const generation = this.generation;
    this.planBusy = true; this.snapshot = null; this.q("#plan").hidden = true; this.refresh();
    this.q("#plan-status").textContent = "Zeitplan wird geladen …";
    try {
      const item = await this.getSchedule();
      if (this.generation !== generation) return;
      if (!supportsSimpleSchedule(item))
        throw new Error("Der vorhandene Plan hat mehrere Blöcke an einem Tag oder Sonderzeiten. Er bleibt unverändert. Bitte über die Home-Assistant-Helfer bearbeiten.");
      this.snapshot = item;
      this.q("#days").replaceChildren(...WEEK.map(([k,label]) => {
        const node = document.createElement("div");
        node.className = "day"; node.dataset.day = k;
        node.innerHTML = '<label><input type="checkbox"><span></span></label><input type="time"><input type="time">';
        const [enabled, from, to] = node.querySelectorAll("input");
        const block = item[k][0];
        node.querySelector("span").textContent = label;
        from.setAttribute("aria-label", label + " Beginn");
        to.setAttribute("aria-label", label + " Ende");
        enabled.checked = !!block;
        from.value = clockPart(block?.from) || (k === "saturday" || k === "sunday" ? "12:00" : "14:00");
        to.value = clockPart(block?.to) || "20:00";
        const toggle = () => { from.disabled = to.disabled = !enabled.checked; };
        enabled.onchange = toggle; toggle();
        return node;
      }));
      this.q("#plan").hidden = false;
      this.q("#plan-status").textContent = "Geladen: " + item.name;
    } catch (e) {
      if (this.generation === generation) this.q("#plan-status").textContent = e instanceof Error ? e.message : "Zeitplan konnte nicht geladen werden.";
    } finally { if (this.generation === generation) { this.planBusy = false; this.refresh(); } }
  }
  async saveSchedule() {
    if (this.planBusy || !this.snapshot || this._hass?.user?.is_admin !== true) return;
    const generation = this.generation, baseline = this.snapshot;
    this.planBusy = true; this.refresh();
    try {
      const rows = Object.fromEntries([...this.shadowRoot.querySelectorAll(".day")].map(node => {
        const [enabled, from, to] = node.querySelectorAll("input");
        return [node.dataset.day, {enabled:enabled.checked, from:from.value, to:to.value}];
      }));
      const payload = changedSchedule(baseline, rows);
      const latest = await this.getSchedule();
      if (this.generation !== generation) return;
      if (!sameSchedule(latest, baseline))
        throw new Error("Der Zeitplan wurde inzwischen woanders geändert. Bitte neu laden. Nichts wurde überschrieben.");
      const result = await this._hass.callWS({type:"schedule/update", schedule_id:baseline.id, ...payload});
      if (this.generation !== generation) return;
      this.snapshot = normalizeSchedule(result);
      this.q("#plan-status").textContent = "Heizzeiten in Home Assistant gespeichert.";
    } catch (e) {
      if (this.generation === generation) this.q("#plan-status").textContent = e instanceof Error ? e.message : "Speichern nicht bestätigt. Bitte Zeitplan neu laden.";
    } finally { if (this.generation === generation) { this.planBusy = false; this.refresh(); } }
  }
  async savePresets() {
    const generation = this.generation;
    const c = this.q("#comfort"), s = this.q("#setback"), status = this.q("#preset-status");
    if (this.presetBusy || this._hass?.user?.is_admin !== true ||
        !isEntity(this.config.comfort,"input_number") || !isEntity(this.config.setback,"input_number") ||
        this.config.comfort === this.config.setback || c.disabled || s.disabled) return;
    const newC = numeric(c.value), newS = numeric(s.value);
    const oldC = numeric(this.state("comfort")?.state), oldS = numeric(this.state("setback")?.state);
    const a = readings(this.state("climate"), this.unit());
    if (newC === null || newS === null || oldC === null || oldS === null ||
        !c.checkValidity() || !s.checkValidity() || newS > newC ||
        a.lo === null || a.hi === null || newS < a.lo || newC > a.hi) {
      status.textContent = "Gültige Temperaturen im Thermostatbereich eingeben: Absenkung höchstens so hoch wie Heizen.";
      return;
    }
    this.presetBusy = true; this.refresh();
    const order = newC < oldS ? [["setback",newS,oldS],["comfort",newC,oldC]] :
      [["comfort",newC,oldC],["setback",newS,oldS]];
    let updates = 0;
    try {
      for (const [k,value,old] of order) {
        if (this.generation !== generation) return;
        if (value === old) continue;
        await this._hass.callService("input_number","set_value",{value},{entity_id:this.config[k]});
        updates++;
      }
      status.textContent = updates ? "Wunschtemperaturen gespeichert." : "Keine Änderung.";
    } catch { status.textContent = updates ? "Nur ein Wert wurde gespeichert. Bitte beide Helfer prüfen." : "Speichern nicht bestätigt. Bitte die Helfer prüfen."; }
    finally { if (this.generation === generation) { this.presetBusy = false; this.presetDirty = false; this.refresh(); } }
  }
}
class RoomHeatEditor extends HTMLElement {
  constructor() {
    super(); this.attachShadow({mode:"open"});
    this.shadowRoot.innerHTML = `<style>
      :host{display:block}label{display:block;margin:10px 0}
      input,select{width:100%;box-sizing:border-box;min-height:44px;font:inherit;
        display:block;color:inherit;background:var(--card-background-color,#fff);border:1px solid var(--divider-color,#9baec0);
        border-radius:8px;padding:6px;margin-top:4px}
      p{font-size:14px;color:var(--secondary-text-color,#576475)}
    </style><label>Raumname<input id="title"></label><p>Die Raumregelung steuert den Raum. Die Heizkörper links und rechts sind optionale, reine Anzeigen. Nach einem Tausch die Einbauorte neu zuordnen.</p><div id="fields"></div>`;
    this.q("#title").onchange = (e) => this.emit("title", e.target.value.trim());
    for (const [key,label] of ROLES) {
      const field = document.createElement("label");
      field.textContent = label;
      const select = document.createElement("select"); select.id = key;
      select.onchange = () => this.emit(key, select.value);
      field.append(select); this.q("#fields").append(field);
    }
  }
  q(s) { return this.shadowRoot.querySelector(s); }
  setConfig(config) {
    this.config = {...config}; this.q("#title").value = config.title ?? "";
    this.refresh();
  }
  set hass(value) { this._hass = value; this.refresh(); }
  room(id) {
    const e = this._hass?.entities?.[id];
    const area = e?.area_id ?? this._hass?.devices?.[e?.device_id]?.area_id;
    return this._hass?.areas?.[area]?.name ?? "";
  }
  refresh() {
    if (!this.config || !this._hass) return;
    const states = this._hass.states ?? {};
    for (const [key,,domain] of ROLES) {
      const current = this.config[key] || "";
      const ids = Object.keys(states).filter(id => {
        if (!isEntity(id,domain)) return false;
        if (id === current) return true;
        const attrs = states[id].attributes;
        if (key === "analysis") return attrs.raumwaerme_analysis === true;
        if (domain === "sensor") return attrs.device_class === "temperature" || ["°C","°F"].includes(attrs.unit_of_measurement);
        if (domain === "climate") {
          if (DIAGNOSTIC_KEYS.includes(key)) return id!==this.config.climate && !DIAGNOSTIC_KEYS.some(other=>other!==key && this.config[other]===id) && (attrs.hvac_modes?.includes("heat") || numeric(attrs.current_temperature)!==null);
          return !DIAGNOSTIC_KEYS.some(other=>this.config[other]===id) && attrs.hvac_modes?.includes("heat") && (Number(attrs.supported_features) & 1);
        }
        return true;
      });
      if (current && !ids.includes(current)) ids.unshift(current);
      const base = id => (this.room(id) ? this.room(id) + " · " : "") +
        (states[id]?.attributes?.friendly_name ?? id);
      const counts = new Map();
      for (const id of ids) counts.set(base(id),(counts.get(base(id)) ?? 0)+1);
      const label = id => !states[id] ? "Nicht verfügbar · " + id :
        counts.get(base(id))>1 ? base(id) + " (" + id + ")" : base(id);
      ids.sort((a,b) => base(a).localeCompare(base(b),"de") || (a<b?-1:a>b?1:0));
      const sel = this.q("#" + key);
      const signature = JSON.stringify([current,ids.map(id=>[id,label(id)])]);
      if (sel.dataset.signature === signature) continue;
      sel.dataset.signature = signature;
      sel.replaceChildren(new Option("Nicht ausgewählt",""), ...ids.map(id=>new Option(label(id),id)));
      sel.value = current;
    }
  }
  emit(key, value) {
    const cfg = {...this.config,type:"custom:" + TAG};
    if (value) cfg[key] = value; else delete cfg[key];
    this.config = cfg;
    this.dispatchEvent(new CustomEvent("config-changed",{detail:{config:cfg},bubbles:true,composed:true}));
  }
}
if (!customElements.get(EDITOR)) customElements.define(EDITOR, RoomHeatEditor);
if (!customElements.get(TAG)) customElements.define(TAG, RoomHeatCard);
window.customCards = window.customCards || [];
if (!window.customCards.some(card => card.type === TAG)) window.customCards.push({
  type:TAG,name:"Raumwärme",description:"Raumtemperatur, gut erreichbare Sollwertbedienung und Heizungsanalyse.",preview:false
});
export { RoomHeatCard, RoomHeatEditor, changedSchedule, normalizeSchedule, sameSchedule,
  supportsSimpleSchedule, clockPart, canAdjust, numeric, readings, stepTarget, validControl, diagnosticReading,
  overviewReading, synchronizationStatus };

;(()=>{
const tag='raumwaerme-wochenplan'
if(customElements.get(tag))return
class WeekCard extends HTMLElement{
 setConfig(c){this.cfg=c;this.started=false;this.start()}
 set hass(h){this.h=h;this.start()}
 getCardSize(){return 12}
 connectedCallback(){this.start()}
 async start(){
  if(!this.isConnected||!this.h||!this.cfg||this.started)return
  this.started=true
  const token=this.token={}
  this.textContent='Räume werden geladen …'
  try{
   const rooms=await this.h.callWS({type:'raumwaerme/plans'})
   if(token!==this.token)return
   if(!Array.isArray(rooms)||!rooms.length){this.textContent='Kein Raum eingerichtet.';return}
   const root=document.createElement('ha-card')
   root.style.padding='12px'
   this.replaceChildren(root)
   const select=document.createElement('select')
   select.setAttribute('aria-label','Raum auswählen')
   select.style.cssText='max-width:100%;font-size:17px;min-height:48px'
   rooms.forEach(r=>select.add(new Option(r.name,r.id)))
   root.append(select)
   let frame,selected,port
   const open=()=>{
    if(frame&&!confirm('Raum wechseln und ungespeicherte Änderungen verwerfen?')){select.value=selected;return}
    const room=selected=select.value
    port?.close();frame?.remove()
    const f=frame=document.createElement('iframe')
    f.setAttribute('sandbox','allow-scripts')
    f.title='Wochenplan '+select.selectedOptions[0].text
    f.style.cssText='display:block;width:100%;height:76vh;border:0'
    f.onload=()=>{
     if(f!==frame)return
     const channel=new MessageChannel()
     port=channel.port1
     const outgoing=port
     outgoing.onmessage=async({data})=>{
      if(f!==frame||token!==this.token||!this.isConnected)return
      const req={type:'raumwaerme/plans',room}
      if(data.payload!==null)req.draft=data.payload
      try{outgoing.postMessage({id:data.id,reply:await this.h.callWS(req)})}
      catch{outgoing.postMessage({id:data.id})}
     }
     f.contentWindow.postMessage('init','*',[channel.port2])
    }
    f.srcdoc="<!doctype html><html lang=\"de\"><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><title>Raumw\u00e4rme \u00b7 Wochenplan</title>\n<style>\n:root{color-scheme:light}*{box-sizing:border-box}body{margin:0 auto;padding:10px;max-width:980px;background:#f4f6f7;font:16px/1.45 system-ui;color:#243746}main{background:white;border:1px solid #dfe5e9;border-radius:16px;padding:clamp(12px,3vw,26px)}h1{font-size:24px;margin:0 0 16px}h2{font-size:18px;margin:16px 0 8px}p{margin:8px 0}small,.hint{font-size:14px;color:#516575}button,input,select{font:inherit;min-height:44px;background:white;border:1px solid #cbd4da;color:inherit;padding:8px 12px;border-radius:8px;max-width:100%}button{cursor:pointer;font-weight:600}button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid #176a81;outline-offset:2px}button:disabled{opacity:.5;cursor:default}.go{background:#176a81;color:white;border:1px solid #176a81}.row{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.mode{display:grid;grid-template-columns:1fr 1fr;gap:8px}.mode button[aria-pressed=true]{background:#e8f4f7;border:2px solid #176a81;color:#16566c}.fields{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:12px 0}.fields .wide{grid-column:1/-1}label{display:grid;gap:4px;font-size:14px;font-weight:600}label input,label select{width:100%}.axis,.day{display:grid;grid-template-columns:100px minmax(0,1fr) 22px;gap:10px;align-items:center}.axis{font-size:12px;color:#627480;padding:0 8px 4px}.axis span{display:flex;justify-content:space-between}.day{width:100%;text-align:left;border:0;border-bottom:1px solid #e6eaed;border-radius:5px;padding:8px;min-height:56px;font-weight:600}.day[aria-expanded=true]{background:#edf5f7}.track{height:13px;border-radius:4px;background:#e2e8ee;position:relative;overflow:hidden}.track i{display:block;position:absolute;top:0;bottom:0;background:#d88f3a;border-radius:3px}.day small{display:block;margin-top:3px;font-weight:400}.detail{border:1px solid #cbd4da;border-radius:10px;padding:12px;margin:6px 0 10px 0;background:#f9fbfc}.block{display:flex;align-items:center;gap:5px;flex-wrap:wrap;margin:6px 0}.block select{padding:7px;min-width:52px}.block button{color:#953d29}.copygrid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:10px 0}.copygrid label{display:flex;align-items:center;border:1px solid #cbd4da;border-radius:7px;padding:7px;min-height:44px}.copygrid input{width:18px;min-height:18px;accent-color:#176a81}.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:13px;color:#516575;margin:10px 0}.legend i{display:inline-block;width:12px;height:12px;border-radius:2px;margin-right:5px}.legend .heat{background:#d88f3a}.legend .setback{background:#e2e8ee}footer{margin-top:16px;border-top:1px solid #dfe5e9;padding-top:14px;display:grid;grid-template-columns:1fr 1fr;gap:8px}#msg{color:#853019;font-weight:600;white-space:pre-wrap}#active{background:#f0f5f6;border-radius:10px;padding:12px;margin-top:15px}#active h2{margin:0 0 6px}#activation:not(:empty){border:1px solid #cbd4da;border-radius:10px;padding:12px;margin-top:8px}#activation hr{border:0;border-top:1px solid #dfe5e9}.active-action{margin-top:8px}@media(max-width:500px){body{padding:4px}main{padding:10px}.axis,.day{grid-template-columns:82px minmax(0,1fr) 15px;gap:6px}.mode button{padding:7px;font-size:14px}.day{font-size:14px}.copygrid{grid-template-columns:repeat(2,1fr)}.block select{min-width:45px;padding:4px}.block button{min-height:40px;padding:5px}.fields{gap:7px}}\n.timeinput{width:100%;margin:8px 0;font:16px monospace}.block select{font-size:16px}.tools{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0}.tools button{flex:auto} .copygrid input{width:24px;height:24px} .day{overflow-wrap:anywhere} #msg{position:sticky;bottom:0;background:#fff2db}#msg:not(:empty){padding:10px}</style><main id=\"app\"></main><p id=\"msg\" role=\"alert\"></p>\n<script>\nconst days='Montag Dienstag Mittwoch Donnerstag Freitag Samstag Sonntag'.split(' '), keys='mon tue wed thu fri sat sun'.split(' ').map(k=>'schedule_'+k)\nconst $=s=>document.querySelector(s), app=$('#app'), storage='rw22.pilot04', clone=x=>JSON.parse(JSON.stringify(x))\nconst safe=x=>String(x).replace(/[&<>\"']/g,c=>'&#'+c.charCodeAt(0)+';')\nconst options=(a,v)=>a.map(x=>'<option value=\"'+safe(x)+'\" '+(x===v?'selected':'')+'>'+safe(x)+'</option>').join('')\nfunction blank(){return {plan_name:'',schedule_comfort:20.5,schedule_setback:19,...Object.fromEntries(keys.map(k=>[k,'']))}}\nlet plans=[{...blank(),plan_name:'B\u00fcro \u00b7 Beispiel',...Object.fromEntries(keys.slice(0,5).map(k=>[k,'06:00-08:00, 13:00-17:00']))}],index,draft,mode,stamp,storageReady=true,storageProblem=''\n// This card runs in an opaque sandboxed iframe. Native window.confirm is\n// suppressed by Chromium there; use a real accessible in-card dialog.\nfunction confirmAction(message){\n if(document.querySelector('dialog[open]'))return Promise.resolve(false)\n return new Promise(resolve=>{\n  const d=document.createElement('dialog'), title=document.createElement('p'), actions=document.createElement('div')\n  d.setAttribute('aria-label','\u00c4nderung best\u00e4tigen');d.style.cssText='max-width:min(90vw,440px);padding:16px;border:1px solid #cbd4da;border-radius:12px;color:#243746'\n  title.textContent=message;actions.className='row'\n  const no=document.createElement('button'),yes=document.createElement('button')\n  no.type=yes.type='button';no.textContent='Abbrechen';yes.textContent='Best\u00e4tigen';yes.className='go'\n  no.onclick=()=>d.close('no');yes.onclick=()=>d.close('yes')\n  d.addEventListener('close',()=>{const ok=d.returnValue==='yes';d.remove();resolve(ok)},{once:true})\n  actions.append(no,yes);d.append(title,actions);document.body.append(d);d.showModal();no.focus()\n })\n}\nfunction tell(s){$('#msg').textContent=s}\nlet textMode=false;let opened=-1,copyOpen=false,initialDraft=null\nconst isDirty=()=>!!draft&&initialDraft!==null&&(JSON.stringify({...draft,plan_name:$('#name')?.value??draft.plan_name,schedule_comfort:Number(($('#comfort')?.value??String(draft.schedule_comfort)).replace(',','.')),schedule_setback:Number(($('#setback')?.value??String(draft.schedule_setback)).replace(',','.'))})!==initialDraft)\nasync function switchPlan(i){if(isDirty()&&!await confirmAction('Ungespeicherte \u00c4nderungen verwerfen?')){if($('#planselect'))$('#planselect').value=String(index);return}edit(i)}\nfunction home(){edit(plans.length?Math.min(Math.max(index??0,0),plans.length-1):-1)}\nfunction edit(i,source=null){\n tell('');index=i;draft=source?clone(source):i<0?blank():clone(plans[i]);opened=-1;copyOpen=false;initialDraft=JSON.stringify(draft)\n app.innerHTML=`<h1>Heizplan</h1>\n <div class=\"mode\"><button aria-pressed=\"${i<0}\" onclick=\"switchPlan(-1)\" ${plans.length>=5&&i>=0?'disabled':''}>\uff0b Neuen Heizplan anlegen</button><button aria-pressed=\"${i>=0}\" onclick=\"switchPlan(0)\" ${plans.length?'':'disabled'}>Vorhandenen Heizplan bearbeiten</button></div>\n <div class=\"fields\">\n ${i>=0?`<label class=\"wide\">Heizplan ausw\u00e4hlen<select id=\"planselect\" onchange=\"switchPlan(Number(this.value))\">${plans.map((p,j)=>`<option value=\"${j}\" ${j===i?'selected':''}>${safe(p.plan_name)}</option>`).join('')}</select></label>`:''}\n <label class=\"wide\">Name des Heizplans<input id=\"name\" maxlength=\"48\" placeholder=\"Name eingeben\" value=\"${safe(draft.plan_name)}\"></label>\n ${['comfort','setback'].map((k,j)=>`<label>${j?'Absenktemperatur':'Komforttemperatur'} (\u00b0C)<select id=\"${k}\">${options(Array.from({length:51},(_,i)=>(5+i/2).toFixed(1).replace('.',',')),draft['schedule_'+k].toFixed(1).replace('.',','))}</select></label>`).join('')}</div>\n <h2>Wochen\u00fcbersicht</h2><div class=\"axis\"><span></span><span>${[0,6,12,18,24].map(t=>`<b>${t}</b>`).join('')}</span><span></span></div>\n <div id=\"week\"></div><div class=\"legend\"><span><i class=\"heat\"></i>Komfort</span><span><i class=\"setback\"></i>Absenkung</span></div>\n <footer><button onclick=\"switchPlan(index)\">Abbrechen</button><button class=\"go\" onclick=\"save(false)\">Speichern</button></footer>\n <p class=\"hint\">Speichern \u00e4ndert nur den Heizplan. Aktivieren ist eine getrennte Entscheidung.</p><div id=\"pilot\"></div><div id=\"activation\"></div>`\n render();pilot();if(storageProblem)tell(storageProblem);if(connected&&uncertain)tell(uncertainText);scrollTo(0,0)\n}\nfunction parse(s){\n if(!s.trim())return []\n const a=s.split(',').map(x=>x.trim())\n if(a.length>12||a.some(x=>!/^([01]\\d|2[0-3]):[0-5]\\d-(?:([01]\\d|2[0-3]):[0-5]\\d|24:00)$/.test(x)||x.slice(0,5)===x.slice(6)))throw Error('Bitte bis zu 12 Zeitr\u00e4ume wie 06:00-08:00, 13:00-17:00 eingeben. Start und Ende m\u00fcssen verschieden sein.')\n return a\n}\nfunction validate(p){\n if(!p||typeof p!=='object'||typeof p.plan_name!=='string'||!p.plan_name.trim()||p.plan_name.length>48||[p.schedule_comfort,p.schedule_setback].some(v=>typeof v!=='number'||!Number.isFinite(v)||v<5||v>30||!Number.isInteger(2*v))||p.schedule_comfort<p.schedule_setback||keys.some(k=>typeof p[k]!=='string'))throw Error('Ung\u00fcltiger gespeicherter Heizplan.')\n const seen=new Set()\n keys.forEach((k,i)=>{for(const r of parse(p[k])){\n const [h,m,H,M]=r.split(/[:-]/).map(Number),start=60*h+m,end=60*H+M,len=end===1440?1440-start:(end-start+1440)%1440\n for(let t=0;t<len;t++){const id=(1440*i+start+t)%10080;if(seen.has(id))throw Error(days[Math.floor(id/1440)]+' \u00b7 Heizzeiten \u00fcberschneiden sich.');seen.add(id)}\n }})\n}\nfunction toggleDay(i){opened=opened===i?-1:i;copyOpen=false;render()}\nfunction change(i,j,v){const a=draft[keys[i]].split(',').map(x=>x.trim()).filter(Boolean);if(v===null)a.splice(j,1);else if(a.length<12)a.push(v);draft[keys[i]]=a.join(', ');render()}\nfunction minute(t){const [h,m]=t.split(':').map(Number);return h*60+m}\nfunction segments(i){const result=[];for(const j of [((i+6)%7),i]){try{for(const r of parse(draft[keys[j]])){const [f,t]=r.split('-').map(minute);if(j===i){result.push([f,t>f?t:1440])}else if(t<f&&t>0){result.push([0,t])}}}catch{}}return result.map(([f,t])=>`<i style=\"left:${100*f/1440}%;width:${100*(t-f)/1440}%\"></i>`).join('')}\nfunction summary(i){try{return parse(draft[keys[i]]).join(' \u00b7 ')||'Keine Heizzeit'}catch{return 'Zeiten pr\u00fcfen'}}\nfunction render(){\n $('#week').innerHTML=keys.map((k,i)=>`<button class=\"day\" aria-expanded=\"${opened===i}\" onclick=\"toggleDay(${i})\"><span>${days[i]}</span><span><span class=\"track\" style=\"display:block\">${segments(i)}</span><small>${safe(summary(i))}</small></span><span>${opened===i?'\u2212':'\u270e'}</span></button>${opened===i?`<section class=\"detail\"><b>${days[i]} bearbeiten</b><div>${windows(i)}</div><p class=\"hint\">Ein fr\u00fcheres Ende liegt am Folgetag.</p><div class=\"row\"><button onclick=\"copyOpen=!copyOpen;render()\">Tage ausw\u00e4hlen</button><button onclick=\"copyTo(${i},[5,6].filter(j=>j!==${i}))\">Auf Sa/So kopieren</button>${i<5?`<button onclick=\"copyWork(${i})\">F\u00fcr Mo\u2013Fr \u00fcbernehmen</button>`:''}</div>${copyOpen?`<div id=\"targets\" class=\"copygrid\">${days.map((d,j)=>j===i?'':`<label><input type=\"checkbox\" value=\"${j}\">${d}</label>`).join('')}</div><button onclick=\"copyDays(${i})\">Zeiten \u00fcbernehmen</button>`:''}<p><button onclick=\"toggleDay(${i})\">Fertig</button></p></section>`:''}`).join('')\n}\nfunction normalized(v){return v.trim().replace(/\\s*[-\u2013]\\s*/g,'-').replace(/\\s*[,;]\\s*/g,', ')}\nfunction toggleInput(i){\n try{draft[keys[i]]=parse(normalized(draft[keys[i]])).join(', ')}\n catch(e){tell(e.message);return}\n textMode=!textMode;tell('');render()\n}\nasync function clearDay(i){\n if(!await confirmAction(days[i]+' \u2013 alle eigenen Heizzeiten l\u00f6schen?'))return\n draft[keys[i]]='';render();tell('Tag im Entwurf geleert.')\n}\nfunction windows(i){\n const tools=`<div class=\"tools\"><button onclick=\"toggleInput(${i})\">${textMode?'Auswahlmen\u00fcs':'Zeiten eintippen'}</button><button onclick=\"clearDay(${i})\" ${draft[keys[i]]?'':'disabled'}>Tag leeren</button></div>`\n if(textMode)return tools+`<label>Heizzeiten f\u00fcr ${days[i]}<input class=\"timeinput\" autocomplete=\"off\" placeholder=\"06:07-08:30, 15:00-20:00\" value=\"${safe(draft[keys[i]])}\" oninput=\"draft[keys[${i}]]=normalized(this.value)\"></label><small>Zum Beispiel 06:07-08:30, 15:00-20:00. Ein leeres Feld entfernt die eigenen Zeiten.</small>`\n\n const a=draft[keys[i]].split(',').map(x=>x.trim()).filter(Boolean)\n if(a.some(r=>!/^([01]\\d|2[0-3]):[0-5]\\d-(([01]\\d|2[0-3]):[0-5]\\d|24:00)$/.test(r))){textMode=true;return windows(i)}\n return tools+(a.length?a.map((r,j)=>'<div class=\"block\">'+r.split(/[:-]/).map((v,n)=>{\n const endOfDay=n===3&&r.slice(6)==='24:00';const values=endOfDay?['00']:Array.from({length:n%2?4:n===2?25:24},(_,x)=>String(x*(n%2?15:1)).padStart(2,'0'));if(!values.includes(v))values.push(v)\n return ['Von',':','bis',':'][n]+` <select aria-label=\"${days[i]} ${j+1} ${n<2?'Von':'Bis'} ${n%2?'Minute':'Stunde'}\" onchange=\"updateTime(this,${i},${j})\" ${endOfDay?'disabled':''}>${options(values.sort(),v)}</select>`\n }).join('')+`<button onclick=\"change(${i},${j},null)\">Entfernen</button></div>`).join(''):'<p class=\"hint\">Keine Heizzeit</p>')+(a.length<12?`<button onclick=\"change(${i},0,'06:00-08:00')\">\uff0b Heizzeit</button>`:'')\n}\nfunction updateTime(el,i,j){const a=draft[keys[i]].split(',').map(x=>x.trim()),v=[...el.parentNode.querySelectorAll('select')].map(s=>s.value);if(v[2]==='24')v[3]='00';a[j]=v[0]+':'+v[1]+'-'+v[2]+':'+v[3];draft[keys[i]]=a.join(', ');render()}\nasync function copyTo(source,list){try{const value=parse(draft[keys[source]]).join(', ');if(!list.length){tell('Bitte mindestens einen Zieltag ausw\u00e4hlen.');return}if(list.some(i=>draft[keys[i]]&&draft[keys[i]]!==value)&&!await confirmAction('Zeiten ersetzen f\u00fcr '+list.filter(t=>draft[keys[t]]&&draft[keys[t]]!==value).map(t=>days[t]).join(', ')+'?'))return;for(const i of list)draft[keys[i]]=value;copyOpen=false;render();tell('Tage im Entwurf \u00fcbernommen. Bitte speichern.')}catch(e){tell(e.message)}}\nfunction copyDays(source){copyTo(source,[...document.querySelectorAll('#targets input:checked')].map(el=>Number(el.value)).filter(i=>i!==source&&keys[i]))}\nfunction copyWork(source){copyTo(source,[0,1,2,3,4].filter(i=>i!==source))}\nlet meta,serial=0\nconst waiting=new Map()\nwindow.rwCatalog=payload=>new Promise((resolve,reject)=>{\n const id=++serial\n waiting.set(id,{resolve,reject})\n port.postMessage({id,payload})\n})\nlet port\nconst connected=typeof window.rwCatalog==='function'\nlet book, pending=false, uncertain=false\nconst fields=['plan_name','schedule_comfort','schedule_setback',...keys].sort()\nconst sameKeys=(x,fields)=>x!==null&&typeof x==='object'&&!Array.isArray(x)&&Object.keys(x).length===fields.length&&fields.every(k=>Object.hasOwn(x,k))\nconst planEqual=(a,b)=>fields.every(k=>a[k]===b[k])\nfunction validatedCatalog(b){\n if(!sameKeys(b,['revision','room','rows'])||typeof b.room!=='string'||!b.room||typeof b.revision!=='string'||!/^[0-9a-f]{64}$/.test(b.revision)||!Array.isArray(b.rows)||b.rows.length>5||book&&b.room!==book.room)throw Error('Katalog ung\u00fcltig')\n const slots=new Set(),ids=new Set(),names=new Set()\n for(const row of b.rows){\n  if(!sameKeys(row,['identity','plan','slot'])||!Number.isInteger(row.slot)||row.slot<0||row.slot>=5||slots.has(row.slot)||row.identity!==b.room+':'+row.slot||ids.has(row.identity)||!sameKeys(row.plan,fields))throw Error('Planidentit\u00e4t ung\u00fcltig')\n  validate(row.plan)\n  const name=row.plan.plan_name.trim().toLowerCase()\n  if(names.has(name))throw Error('Doppelte Namen')\n  slots.add(row.slot);ids.add(row.identity);names.add(name)\n }\n return {...b,rows:[...b.rows].sort((a,b)=>a.slot-b.slot)}\n}\nfunction receive(b,payload=null){\n const next=validatedCatalog(b)\n if(payload){\n  const occupied=new Set(book.rows.map(r=>r.slot))\n  const expected=payload.rows.map(row=>{\n   if(row.slot!==null)return row\n   const slot=[0,1,2,3,4].find(i=>!occupied.has(i))\n   if(slot===undefined)throw Error('Kein freier Platz')\n   occupied.add(slot)\n   return {...row,slot,identity:book.room+':'+slot}\n  })\n  if(next.rows.length!==expected.length||expected.some(x=>!next.rows.some(y=>x.slot===y.slot&&x.identity===y.identity&&planEqual(x.plan,y.plan))))throw Error('Antwort passt nicht zum Entwurf')\n  const changed=expected.length!==book.rows.length||expected.some(x=>!book.rows.some(y=>x.slot===y.slot&&x.identity===y.identity&&planEqual(x.plan,y.plan)))\n  if(changed===(next.revision===book.revision))throw Error('Revision passt nicht zum Entwurf')\n }\n book=next;plans=next.rows.map(row=>row.plan);if(payload&&index<0){const name=$(\"#name\")?.value.trim();index=plans.findIndex(p=>p.plan_name===name)}home()\n}\nconst uncertainText='Katalog nicht verf\u00fcgbar oder Antwort ung\u00fcltig. Speicherung unklar. Seite neu laden und Stand pr\u00fcfen; nicht erneut speichern.'\nasync function requestCatalog(payload){\n let timer\n try{\n  return await Promise.race([window.rwCatalog(payload),new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Zeit\u00fcberschreitung')),10000)})])\n }finally{clearTimeout(timer)}\n}\nasync function save(as){\n if(pending)return\n if(uncertain){tell(uncertainText);return}\n try{\n if(!storageReady)throw Error(storageProblem||'Lokaler Speicher nicht verf\u00fcgbar.')\n const name=$('#name').value.trim(),dest=as||index<0?plans.length:index\n if(!name||plans.some((p,i)=>i!==dest&&p.plan_name.toLowerCase()===name.toLowerCase()))throw Error('Bitte einen eindeutigen Plannamen eintragen.')\n if(dest>=5)throw Error('F\u00fcnf Pl\u00e4ne gespeichert. Bitte einen vorhandenen Plan bearbeiten.')\n const p={...draft,plan_name:name}\n for(const k of ['comfort','setback'])p['schedule_'+k]=Number($('#'+k).value.replace(',','.'))\n if(p.schedule_comfort<p.schedule_setback)throw Error('Absenkung liegt \u00fcber Heiztemperatur.')\n validate(p);keys.forEach(k=>p[k]=parse(p[k]).join(', '))\n const next=plans.slice();next[dest]=p\n if(connected){\n  const payload=clone(book)\n  if(dest===plans.length)payload.rows.push({slot:null,identity:null,plan:p})\n  else payload.rows[dest].plan=p\n  pending=true;app.inert=true\n  try{\n   const reply=await requestCatalog(payload)\n   if(sameKeys(reply,['error'])&&typeof reply.error==='string'&&reply.error.trim()){tell(reply.error);return}\n   receive(reply,payload)\n   tell('In Home Assistant \u00fcbernommen \u00b7 keine Aktivierung.')\n  }catch{uncertain=true;tell(uncertainText)}\n  finally{pending=false;app.inert=false}\n  return\n }\n\n }catch(e){tell(e.message)}\n}\nfunction when(t){\n return new Date(t*1000).toLocaleString('de-DE',{timeZone:'Europe/Berlin',timeZoneName:'short'})\n}\nfunction pilot(){\n const box=$('#pilot');if(!box||!meta)return;const p=meta.base,v=meta.visit\n box.innerHTML=`<section id=\"active\"><h2>Aktiver Heizplan</h2><p>${p?safe(p.plan_name):'Kein vollst\u00e4ndiger Grundplan'}</p><small>${meta.control?'Zeitsteuerung freigegeben':'Zeitsteuerung ausgeschaltet'}</small>${p&&plans.length<5?'<p><button id=\"copybase\">Grundplan als neuen Plan bearbeiten</button></p>':''}${v?`<p>Befristung \u00b7 ${safe(v.name)} von ${when(v.start)} bis ${when(v.end)}</p><button id=\"return\">R\u00fcckkehr planen</button>`:index>=0?'<p><button id=\"activateSelected\">Diesen Plan aktivieren \u2026</button></p>':''}</section>`\n if($('#copybase'))$('#copybase').onclick=async()=>{if(isDirty()&&!await confirmAction('Ungespeicherte \u00c4nderungen verwerfen?'))return;edit(-1,{...clone(p),plan_name:(p.plan_name.slice(0,39)+' \u00b7 Kopie')})}\n if(v)$('#return').onclick=()=>choose(null)\n else if(index>=0)$('#activateSelected').onclick=()=>{if(isDirty()){tell('Bitte erst speichern oder \u00c4nderungen verwerfen.');return}choose(index)}\n}\nfunction choose(i){\n tell('')\n const ret=i===null,p=meta.base\n $('#activation').innerHTML=`<h1>${ret?'Zur\u00fcck zum Grundplan':safe(plans[i].plan_name)}</h1>\n <p>${safe(meta.name)} \u00b7 ${meta.control?'Zeitsteuerung freigegeben':'Zeitsteuerung bleibt ausgeschaltet'}</p>\n <p>${ret?'Eine geplante Ausnahme wird abgebrochen, eine laufende endet sp\u00e4testens in zwei Minuten.':'Dauerhafte Aktivierung ersetzt den Grundplan. Sichere ihn bei Bedarf vorher als Kopie.'}</p>\n <button class=\"go\" id=\"permanent\">${ret?'R\u00fcckkehr zu '+safe(p?.plan_name||'Grundplan')+' best\u00e4tigen':'Dauerhaft aktivieren'}</button>\n ${!ret&&p?'<hr><p>Start in etwa zwei Minuten, danach automatische R\u00fcckkehr zu '+safe(p.plan_name)+'</p><label>Dauer ab Start<select id=\"duration\"><option value=\"15\">15 Minuten</option><option value=\"60\">1 Stunde</option><option value=\"240\">4 Stunden</option><option value=\"1440\">24 Stunden</option></select></label><button class=\"go\" id=\"temporary\">Befristet aktivieren</button>':''}\n <hr><button id=\"cancel\">Abbrechen</button>`\n $('#cancel').onclick=()=>$('#activation').replaceChildren()\n $('#permanent').onclick=()=>activate(i,ret?'return':'permanent',0)\n if($('#temporary'))$('#temporary').onclick=()=>activate(i,'temporary',Number($('#duration').value))\n $('#activation').scrollIntoView({block:'nearest'})\n}\nasync function activate(i,action,minutes){\n if(pending||uncertain){if(uncertain)tell(uncertainText);return}\n const request={room:book.room,revision:book.revision,action,minutes,slot:i===null?null:book.rows[i].slot}\n pending=true;app.inert=true\n try{\n  const result=await requestCatalog(request)\n  if(result?.error){tell(result.error);return}\n  const next=validatedCatalog(result)\n  if(meta.activation!==action||typeof meta.reloaded!=='boolean'||next.rows.length!==book.rows.length||\n     next.rows.some((r,j)=>r.identity!==book.rows[j].identity||!planEqual(r.plan,book.rows[j].plan)))throw Error()\n  if(action==='permanent'&&(!meta.base||!planEqual(meta.base,plans[i])||meta.visit))throw Error()\n  if(action==='temporary'&&(!meta.visit||meta.visit.name!==plans[i].plan_name||meta.visit.end-meta.visit.start!==minutes*60))throw Error()\n  receive(next)\n  tell(meta.reloaded?'Plan \u00fcbernommen \u00b7 Zeitsteuerung unver\u00e4ndert.':'Gespeichert, aber Raum konnte nicht neu geladen werden. Home Assistant pr\u00fcfen.')\n }catch{uncertain=true;tell(uncertainText)}\n finally{pending=false;app.inert=false}\n}\nplans=[]\napp.textContent='Raum wird geladen \u2026'\nwindow.addEventListener('message',e=>{\n if(e.source!==parent||!e.ports[0]||port)return\n port=e.ports[0]\n port.onmessage=({data})=>{\n  const task=waiting.get(data.id)\n  if(!task)return\n  waiting.delete(data.id)\n  if(!data.reply){task.reject(Error());return}\n  if(data.reply.error){task.resolve(data.reply);return}\n  meta=data.reply;task.resolve(meta.catalog)\n }\n requestCatalog(null).then(b=>{if(b.error)throw Error(b.error);receive(b)}).catch(e=>{app.textContent='Planbestand nicht geladen. '+e.message})\n})\n</script></html>"
    root.append(f)
   }
   select.onchange=open;
   if(this.cfg.selectRoom){
     const placeholder=new Option('Raum auswählen …','',true,true)
     placeholder.disabled=true;select.prepend(placeholder);select.value=''
   }else open()
  }catch{this.textContent='Keine Verbindung zum Wochenplan. Adminrechte und Dev23 prüfen.'}
 }
}
customElements.define(tag,WeekCard)
window.customCards.push({type:tag,name:'Raumwärme · Wochenplan',description:'Heizpläne speichern und separat dauerhaft oder befristet aktivieren.',preview:false})
})()

;(()=>{
/* Raumwärme Dev22 · read-only lab */
const M=60000, H=60*M
const num=x=>Number.isFinite(x)?x:null
const heat=x=>num(x)!=null&&x>=5&&x<=35?x:null
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
const iso=s=>typeof s==='string' && /(Z|[+-]\d\d:\d\d)$/.test(s)?Date.parse(s):NaN
const deg=x=>num(x)==null?'–':x.toLocaleString('de-DE',{maximumFractionDigits:2})+' °C'
const clock=(t,z='Europe/Berlin',full=false)=>new Date(t).toLocaleString('de-DE',{timeZone:z,hour:'2-digit',minute:'2-digit',...(full?{day:'2-digit',month:'2-digit',second:'2-digit',timeZoneName:'short'}:{})})
function readState(s,c,now){
 const a=s.attributes||{}, ok=a.raumwaerme_analysis===true&&!['unknown','unavailable'].includes(s.state)
 const d=Array.isArray(a.thermostat_diagnostics)?a.thermostat_diagnostics:[]
 const target=id=>{
  const v=d.find(x=>x?.entity_id===id)
  // Dev21 has no per-target report time. When its diagnostic declares
  // the reading missing/stale, prefer an explicit gap over apparent proof.
  return ok&&v&&!v.error&&!v.actual_error?heat(v.heat_target):null
 }
 const plan=ok&&a.schedule_status==='preview'
 return {t:iso(s.last_updated||s.last_changed),status:ok?s.state:null,
  plan:plan?heat(a.schedule_target):null,name:plan?a.schedule_name||'Planquelle unbekannt':'',
  enabled:plan&&a.schedule_control_enabled===true,next:plan?iso(a.schedule_next):NaN,
  l:target(c.left),r:target(c.right),temp:ok?num(a.indoor_temperature):null,
  quality:ok&&a.indoor_quality==='external'?'external':ok&&a.indoor_quality==='approximate'?'approximate':'unknown',
  src:ok?[a.indoor_source,...(Array.isArray(a.indoor_source_entities)?a.indoor_source_entities:[])].filter(Boolean).join(' · '):'',
  // Optional explicit audit signal. No attribution from state differences.
  proof:ok&&a.rw22_change?.kind==='manual'&&a.rw22_change?.evidence==='verified'&&
   iso(a.rw22_change.at)===iso(s.last_updated)&&[c.left,c.right].includes(a.rw22_change.entity_id)?
   (a.rw22_change.entity_id===c.left?'l':'r'):null}
}
async function load(hass,c,now){
 const dt=t=>encodeURIComponent(new Date(t).toISOString())
 const path='history/period/'+dt(now-25*H)+'?filter_entity_id='+encodeURIComponent(c.entity)+'&end_time='+dt(now)+'&significant_changes_only=0'
 const data=await hass.callApi('GET',path)
 return data.flat().filter(x=>x.entity_id===c.entity)
}
function model(raw,future,start,now,end,gap=15*M){
 const rows=[...new Map(raw.filter(x=>Number.isFinite(x.t)&&x.t<=now).map(x=>[x.t,x])).values()].sort((a,b)=>a.t-b.t)
 const out=[]
 let prev=null,begin=null,hit=null
 for(let i=0;i<rows.length;i++){
  const x=rows[i],next=rows[i+1],stop=Math.min(now,x.t+gap,next?.t??now)
  const linked=prev&&x.t-prev.t<=gap&&prev.status&&x.status
  let changes=[]
  if(linked)for(const k of ['l','r']){
   if(x[k]!=null&&prev[k]!=null&&prev[k]!==x[k])changes.push({k,old:prev[k],value:x[k],manual:x.proof===k})
  }
  const independent=x.quality===undefined||x.quality==='external' // historical unit fixtures omit quality; readState always supplies it
  if(!linked||prev.src!==x.src||prev.quality!==x.quality||!independent||x.temp==null||x.plan!==prev.plan){
   begin=linked&&independent&&prev.quality===x.quality&&x.src&&x.src===prev.src&&x.plan!=null&&prev.plan!=null&&x.plan>prev.plan&&x.temp!=null&&x.temp<x.plan?x.t:null
   hit=null
  }
  if(begin!=null&&hit==null&&x.temp>=x.plan)hit=x.t
  if(stop>start&&stop>x.t){
   const from=Math.max(start,x.t)
   const cut=Number.isFinite(x.next)?Math.max(from,Math.min(stop,x.next)):stop
   const row={...x,from,to:cut,begin,hit,changes,sourceChange:!!(linked&&prev.src!==x.src)}
   if(cut>from)out.push(row)
   if(cut<stop)out.push({...row,from:cut,to:stop,plan:null,name:'',hit:null,begin:null,
    changes:cut===from?changes:[],temp:cut===from?x.temp:null})
  }
  prev=x
 }
 const last=rows.at(-1), active=last&&now-last.t<gap&&last.status
 let until=active&&last.next>now?Math.min(end,last.next):now
 const blocks=Array.isArray(future)?future.map(b=>({from:iso(b?.start),to:iso(b?.end),plan:heat(b?.target),name:b?.name||'Plan'})).filter(b=>b.plan!=null&&b.to>b.from&&b.to>now&&b.from<end).sort((a,b)=>a.from-b.from):[]
 if(active&&last.plan!=null&&until>now&&!blocks.some(b=>b.from<until))
  out.push({from:now,to:until,plan:last.plan,name:last.name,future:true,enabled:last.enabled})
 if(active)for(const b of blocks){
  if(blocks.some(q=>q!==b&&q.from<b.to&&q.to>b.from))continue
  out.push({...b,from:Math.max(now,b.from),to:Math.min(end,b.to),future:true,enabled:last.enabled})
 }
 return out
}
function parts(rows,k){
 let list=[]
 for(const x of rows){
  const v=x[k],last=list.at(-1)
  if(v==null)continue
  const tag=JSON.stringify([v,x.future,k==='plan'?x.name:null,k==='plan'?x.enabled:null])
  if(last&&last.to===x.from&&last.tag===tag)last.to=x.to
  else list.push({from:x.from,to:x.to,v,tag,future:x.future})
 }
 return list
}
const split=rows=>rows.some(x=>!x.future&&x.l!==x.r)
const style=`
:host{display:block;color:#193539;font:15px/1.45 system-ui,sans-serif;--teal:#086956}
*{box-sizing:border-box}main{background:#fcfcf9;border:1px solid #dfe5df;border-radius:20px;overflow:hidden}
header,footer,.top{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
header{padding:21px 22px 15px}h2{font-size:23px;margin:2px 0;letter-spacing:-.7px}small,.hint{font-size:13px;color:#516b6a}
b{font-weight:650}button{font:inherit;color:inherit;cursor:pointer;border:0;background:#edf1ed;border-radius:10px;padding:8px 13px;min-height:44px;min-width:44px}
button.on{color:white;background:var(--teal)}button:disabled{opacity:.42;cursor:default}
.tag{color:#146453;font-size:12px;letter-spacing:1.35px;font-weight:750;text-transform:uppercase}
.top{border-top:1px solid #dde5e1;padding:13px 22px 0}.scroll{overflow-x:auto;padding:0 12px 4px;scrollbar-color:#b4ccc3 transparent}
.board{position:relative;margin:0 auto;min-width:700px;padding:0 12px}.axis,.lane,.curve{position:relative;margin-left:118px;margin-right:22px}
.axis{height:65px}.axis span{position:absolute;bottom:7px;transform:translateX(-50%);font-size:12px;color:#496466}
.lane{height:44px;background:repeating-linear-gradient(130deg,#f3f5f1,#f3f5f1 4px,#ebeee9 4px,#ebeee9 6px);margin-bottom:6px;border-radius:6px}
.key{position:absolute;width:115px;left:-118px;top:50%;transform:translateY(-50%);font-weight:600;font-size:14px}
.blk{position:absolute;top:0;height:100%;border-radius:5px;border-right:2px solid white;overflow:hidden;white-space:nowrap;display:grid;place-items:center;font-size:13px;font-weight:650}
.future{border:2px dashed #7b725c;background:#fff9eb!important}
.curve{height:150px;margin-top:12px}.grid{position:absolute;left:130px;right:34px;top:0;bottom:0;pointer-events:none}
.now,.cursor,.tick{position:absolute;top:43px;bottom:0;border-left:1px solid #294c4926}
.now{border-left:2px solid #b04329;top:28px}.now b{position:absolute;transform:translate(-50%,-100%);background:#a53d27;color:white;font-size:12px;padding:3px 8px;border-radius:6px}
.cursor{border-left:2px dotted #143f3c}.info{background:#eef4f0;border-top:1px solid #dae5df;padding:14px 22px;overflow-wrap:anywhere}
.summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(111px,1fr));gap:7px;margin:10px 0}.summary strong{display:block;font-size:19px}
.line{margin:4px 0}.amber{color:#94401b}.hint{padding:7px 22px 14px}
@media(max-width:600px){header,.info,.top{padding:12px}h2{font-size:20px}.summary{grid-template-columns:1fr 1fr}}
`
class Analysis extends HTMLElement{
 constructor(){
  super();this.attachShadow({mode:'open'});this.range=6;this.raw=[];this.note='Verlauf wird geladen …';this.serial=0
 }
 setConfig(c){
  if(!/^sensor\.[a-z0-9_]+$/.test(c.entity)||![c.left,c.right].every(x=>/^climate\.[a-z0-9_]+$/.test(x))||c.left===c.right)
   throw Error('Analyse-Sensor und zwei unterschiedliche Thermostate angeben.')
  this.c={...c};this.gap=(c.max_gap_minutes>0&&c.max_gap_minutes<=60?Number(c.max_gap_minutes):15)*M
  this.serial++;this.busy=false;this.raw=[];this.selected=null;this.last=null;this.fetched=0
  if(this.h)this.refresh()
 }
 getCardSize(){return 12}
 set hass(h){this.h=h;if(this.isConnected&&this.c)this.refresh()}
 connectedCallback(){if(this.h&&this.c)this.refresh();this.timer=setInterval(()=>{if(this.h&&this.c)this.refresh()},30000)}
 disconnectedCallback(){clearInterval(this.timer);this.serial++;this.busy=false}
 async refresh(){
  const now=Date.now(),s=this.h.states[this.c.entity]
  if(!s){this.serial++;this.busy=false;this.last=null;this.raw=[];this.fetched=0;this.note='Analyse-Sensor fehlt';this.draw([],[],now);return}
  if(!this.busy&&now-this.fetched>=300000){
   this.busy=true;const id=++this.serial
   try{const states=await load(this.h,this.c,now)
    if(this.serial!==id)return
    this.raw=states;this.note=states.length?'':'Kein gespeicherter Verlauf'
   }catch{if(this.serial!==id)return;this.raw=[];this.note='Verlauf nicht abrufbar · nur aktueller Stand'}
   finally{if(id===this.serial){this.busy=false;this.fetched=Date.now()}}
  }else if(this.busy||this.last===s&&now-this.rendered<30000)return
  this.rendered=Date.now();this.last=this.h.states[this.c.entity]
  if(!this.last)return
  this.raw=this.raw.filter(x=>iso(x.last_updated)>this.rendered-26*H&&x.last_updated!==this.last.last_updated)
  this.raw.push(this.last)
  this.draw(this.raw.map(x=>readState(x,this.c)),this.last.attributes?.rw22_preview,this.rendered)
 }
 draw(raw,future,now){
  this.input=[raw,future,now]
  const z=this.h?.config?.time_zone||'Europe/Berlin', fmt=(t,f=false)=>clock(t,z,f)
  const span=this.range*H,start=now-span*2/3,end=now+span/3
  const rows=model(raw,future,start,now,end,this.gap)
  const p=t=>100*(t-start)/span, pc=t=>p(t)+'%'
  const temp=rows.filter(x=>x.temp!=null)
  const min=Math.floor(Math.min(18,...temp.map(x=>x.temp))),max=Math.ceil(Math.max(24,...temp.map(x=>x.temp)))
  const y=v=>132-116*(v-min)/(max-min)
  const ticks=[]
  const step=this.range===6?H:2*H
  for(let t=Math.ceil(start/step)*step;t<end;t+=step)ticks.push(t)
  const repeated=t=>ticks.filter(b=>fmt(b)===fmt(t)).length>1
  const axis=ticks.map(t=>`<span style="left:${pc(t)}">${fmt(t)}${repeated(t)?' '+fmt(t,true).split(' ').at(-1):''}</span>`).join('')
  const lanes=[['status','Betrieb'],['plan','Heizplan'],...(split(rows)?[['l','Links · Soll'],['r','Rechts · Soll']]:[['l','Beide · Soll']])]
  const bands=lanes.map(([k,label])=>`<div class="lane"><div class="key">${label}</div>${parts(rows,k).map(b=>{
   const w=p(b.to)-p(b.from),status=k==='status'
   const color=status?(/Aufheiz/.test(b.v)?'#9ed7bd':/Warte/.test(b.v)?'#e0e6df':'#ccdeea'):b.v>=24?'#f2b598':b.v>=20?'#f5d69f':'#c3dfee'
   const title=status?b.v:deg(b.v)
   return `<div class="blk ${b.future?'future':''}" style="left:${pc(b.from)};width:${w}%;background:${color}" title="${esc(title)}">${w>(status?title.length*1.35:7)?esc(title):''}</div>`
  }).join('')}</div>`).join('')
  const paths=temp.map((x,i)=>{
   const a=temp[i-1]
   return (!a||a.to!==x.from||a.src!==x.src?'M':'L')+p(x.t)*10+' '+y(x.temp)
  }).join(' ')
  const curve=`<div class="curve"><div class="key">Raum · °C</div><svg width="100%" height="150" viewBox="0 0 1000 150" preserveAspectRatio="none">
   <path d="M0 16H1000 M0 74H1000 M0 132H1000" stroke="#cad8d1"/>
   <path d="${paths}" fill="none" stroke="#087467" stroke-width="3" vector-effect="non-scaling-stroke"/>
   ${temp.map(x=>`<circle cx="${p(x.t)*10}" cy="${y(x.temp)}" r="2" fill="#087467"/>`).join('')}</svg>
   ${[max,(min+max)/2,min].map(v=>`<small style="position:absolute;left:-32px;top:${y(v)-10}px">${v.toLocaleString('de-DE')}</small>`).join('')}</div>`
  const root=this.shadowRoot,old=root.querySelector('.scroll')?.scrollLeft||0
  const events=[...new Set([start,...lanes.flatMap(([k])=>parts(rows,k).flatMap(b=>[b.from,b.to])),...rows.filter(x=>x.sourceChange||x.changes?.length||x.hit===x.t).map(x=>x.from),now])].filter(t=>t<end).sort((a,b)=>a-b)
  const first=rows.find(x=>x.changes?.some(e=>e.manual))
  let t=this.selected??(this.demo&&first?first.from:now-1)
  t=Math.max(start,Math.min(end-1,t))
  const current=raw.filter(x=>x.t<=now&&now-x.t<this.gap).sort((a,b)=>b.t-a.t)[0]
  root.innerHTML=`<style>${style}</style><main><header><div><div class="tag">Raumwärme · Analyse ${this.demo?' · Beispieldaten':''}</div>
   <h2>${esc(this.c.title||'Raumverlauf')}</h2><small>${esc(fmt(now,true))} · ${deg(current?.temp)} Raum</small></div>
   <div>${[6,12,24].map(h=>`<button data-range="${h}" class="${h===this.range?'on':''}">${h} h</button>`).join(' ')}</div></header>
   <div class="top"><b>${esc(fmt(start,true).slice(0,6))} ${fmt(start)} – ${esc(fmt(end,true).slice(0,6))} ${fmt(end)}</b><small>┄ Vorschau &nbsp; / &nbsp; Schraffur = keine Daten</small></div>
   <div class="scroll"><div class="board" style="min-width:${this.range===24?1020:700}px"><div class="axis">${axis}</div>${bands}${curve}
   <div class="grid">${rows.filter(x=>x.changes?.some(e=>e.manual)&&x.t>=start).map(x=>`<b style="position:absolute;top:147px;color:#762c56;left:${pc(x.t)};transform:translateX(-50%)">◆</b>`).join('')}${ticks.map(v=>`<i class="tick" style="left:${pc(v)}"></i>`).join('')}<div class="now" style="left:${pc(now)}"><b>Jetzt</b></div><div class="cursor"></div></div></div></div>
   <div class="hint">◆ Manuell bestätigt · Block antippen · Pfeile für kurze Abschnitte. Sollwerte aus der Analyse, kein Nachweis physischer Befehlsausführung. ${esc(this.note)} ${current?.next>now?'Nächster Wechsel '+esc(fmt(current.next,true)):''}</div>
   <div class="info"><footer><b id="when"></b><div><button id="prev" aria-label="Voriger Wechsel">←</button> <button id="next" aria-label="Nächster Wechsel">→</button></div></footer><section aria-live="polite"></section></div></main>`
  const $=s=>root.querySelector(s)
  function show(value){
   t=Math.max(start,Math.min(end-1,value))
   const i=events.filter(v=>v<=t).length-1,x=rows.find(b=>b.from<=t&&t<b.to)
   $('.cursor').style.left=pc(t)
   $('#prev').disabled=i===0;$('#next').disabled=i===events.length-1
   $('#when').textContent=fmt(events[i],true)+' – '+fmt(events[i+1]||end,true)
   const details=$('section')
   if(!x){details.textContent=t>=now?'Keine weitere belegte Vorschau':'Keine Verlaufsdaten';return}
   const ok=x.plan!=null&&x.l===x.plan&&x.r===x.plan
   const missing=x.l==null||x.r==null
   const summary=x.future?'Vorschau':!x.status?'Messlücke':missing?'Rückmeldung fehlt':x.plan==null?'Kein Planwert':ok?'Beide Sollwerte stimmen mit dem Plan überein':'Abweichung vom Plan'
   const planBlock=parts(rows,'plan').find(b=>b.from<=t&&t<b.to)
   const matches=['l','r'].map(k=>rows.find(b=>!b.future&&b.from>=planBlock?.from&&b.from<=t&&b[k]===x.plan))
   const info=[['Plan',x.plan],...x.future?[]:[['Links',x.l],['Rechts',x.r],['Raum',x.temp]]]
   const changes=rows.filter(b=>b.from>=events[i]&&b.from<(events[i+1]||end)).flatMap(b=>(b.changes||[]).map(e=>
    fmt(b.t,true)+' · '+(e.k==='l'?'Links':'Rechts')+' '+deg(e.old)+' → '+deg(e.value)+' · '+(e.manual?'Manuell bestätigt':'Quelle unbekannt')))
   details.innerHTML=`<div class="summary">${info.map(([k,v])=>`<div><small>${k}</small><strong>${deg(v)}</strong></div>`).join('')}</div>
    <b class="${ok||x.future?'':'amber'}">${summary}</b> · ${esc(x.status||'')}
    <div class="line">${esc(x.name||'Plan unbekannt')} ${planBlock?fmt(planBlock.from)+'–'+fmt(planBlock.to):''} ${x.enabled?'':'· Steuerung nicht bestätigt'}</div>
    ${!x.future&&planBlock?'<div>Im sichtbaren Planblock zuerst passend gemeldet · '+matches.map((m,i)=>(i?'R ':'L ')+(m?fmt(m.t):'–')).join(' / ')+'</div>':''}
    ${changes.map(c=>'<div class="line">'+esc(c)+'</div>').join('')}
    ${x.hit!=null?`Erstmals am Ziel um ${fmt(x.hit)} · ${Math.round((x.hit-x.begin)/M)} min nach Plananstieg<br>`:''}
    ${x.future?'':`<small>Analysezeit ${fmt(x.t,true)} · ${x.quality==='approximate'?'Näherung · ':x.quality==='unknown'?'Messqualität unbekannt · ':''}${x.sourceChange?'Quellenwechsel · ':''}${esc(x.src||'Quelle unbekannt')}</small>`}`
  }
  const pick=v=>{show(v);this.selected=t}
  for(const b of root.querySelectorAll('[data-range]'))b.onclick=()=>{this.range=+b.dataset.range;this.draw(...this.input)}
  $('.board').onclick=e=>{const box=$('.grid').getBoundingClientRect();if(e.clientX>=box.left&&e.clientX<=box.right)pick(start+span*(e.clientX-box.left)/box.width)}
  for(const dir of [-1,1])$(dir<0?'#prev':'#next').onclick=()=>{
   pick(events[events.filter(v=>v<=t).length-1+dir]);const s=$('.scroll')
   s.scrollLeft=130+p(t)/100*$('.grid').clientWidth-s.clientWidth/2
  }
  $('.scroll').scrollLeft=old;show(t)
 }
}
if(!customElements.get('raumwaerme-analyse'))customElements.define('raumwaerme-analyse',Analysis)

window.customCards.push({type:"raumwaerme-analyse",name:"Raumwärme · Analyse",description:"Nur lesender Temperatur- und Sollwertverlauf",preview:false});
})();


;(()=>{
/* Raumwärme Dev024 · Tagesanalyse · nur lesend */
const M=60000, H=60*M
const num=x=>Number.isFinite(x)?x:null
const heat=x=>num(x)!=null&&x>=5&&x<=35?x:null
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
const iso=s=>typeof s==='string' && /(Z|[+-]\d\d:\d\d)$/.test(s)?Date.parse(s):NaN
const deg=x=>num(x)==null?'–':x.toLocaleString('de-DE',{maximumFractionDigits:2})+' °C'
const clock=(t,z='Europe/Berlin',full=false)=>new Date(t).toLocaleString('de-DE',{timeZone:z,hour:'2-digit',minute:'2-digit',...(full?{day:'2-digit',month:'2-digit',second:'2-digit',timeZoneName:'short'}:{})})

const zone='Europe/Berlin'
const dayFormatter=new Intl.DateTimeFormat('sv-SE',{timeZone:zone,year:'numeric',month:'2-digit',day:'2-digit'})
const day=t=>dayFormatter.format(t)
function shift(d,n){return new Date(Date.parse(d+'T12:00Z')+n*24*H).toISOString().slice(0,10)}
function midnight(d){
 const utc=Date.parse(d+'T00:00Z')
 return day(utc-2*H)===d?utc-2*H:utc-H
}
const bounded=(x,min,max)=>num(x)!=null&&x>=min&&x<=max?x:null
const palette=['#ffb454','#d39bff','#ff899f','#b4d979','#e3d16f']
function sample(s,devices){
 const a=s.attributes||{},ok=a.raumwaerme_analysis===true&&!['unknown','unavailable'].includes(s.state)
 const list=ok&&Array.isArray(a.thermostat_diagnostics)?a.thermostat_diagnostics:[]
 const plan=ok&&a.schedule_status==='preview'
 const t=iso(s.last_updated||s.last_changed)
 const evidence=a.rw23_measurement_reports, reportsKnown=!!evidence&&typeof evidence==='object'
 const row={t,display:ok&&a.rw24_display&&typeof a.rw24_display==='object'?a.rw24_display:null,reportsKnown,roomReport:num(evidence?.room),humidityReport:num(evidence?.humidity),status:ok?s.state:null,plan:plan?heat(a.schedule_target):null,
   enabled:plan&&a.schedule_control_enabled===true,next:plan?iso(a.schedule_next):NaN,
   name:plan?((a.schedule_temporary_name&&a.schedule_name===a.schedule_temporary_name?'Befristet · ':'Wochenplan · ')+(a.schedule_name||'ohne Namen')):'',
   src:ok?[a.indoor_source,...(a.indoor_source_entities||[])].filter(Boolean).join(' · '):'',
   temp:ok?bounded(a.external_indoor_temperature,-40,70):null,
   rh:ok?bounded(a.mold_indoor_humidity,0,100):null,
   warm:ok?a.rw23_warmup:null, comfort:ok?a.rw23_comfort:null,
   quality:ok&&a.indoor_source==='external'?'external':'unknown'}
 devices.forEach(({id},i)=>{
   const v=list.find(d=>d?.entity_id===id)
   row['a'+i]=v&&!v.actual_error?bounded(v.actual,-10,55):null
   row['s'+i]=v&&!v.error?heat(v.heat_target):null
   row['fault'+i]=ok&&['missing','unknown','unavailable'].includes(v?.mode)
   const audit=a.rw22_change
   if(ok&&audit?.kind==='manual'&&audit.evidence==='verified'&&audit.entity_id===id&&iso(audit.at)===t)row.proof='s'+i
 })
 return row
}
// Vollständige Attribute sind nötig, auch bei unverändertem Status.
async function history(h,ids,start,end){
 const values=await h.callWS({type:'history/history_during_period',start_time:new Date(start).toISOString(),
   end_time:new Date(end).toISOString(),entity_ids:ids,minimal_response:false,no_attributes:false,significant_changes_only:false})
 return ids.map(id=>(values[id]||[]).map(r=>({state:r.s??r.state,attributes:r.a??r.attributes,
   last_updated:Number.isFinite(r.lu??r.lc)?new Date((r.lu??r.lc)*1000).toISOString():r.last_updated||r.last_changed})))
}
function model(raw,future,start,now,end,gap,keys){
 const rows=[...new Map(raw.filter(x=>Number.isFinite(x.t)&&x.t<=now).map(x=>[x.t,x])).values()].sort((a,b)=>a.t-b.t)
 const ageLimit=Math.min(gap,15*M)
 const expiry=(x,k)=>!x.reportsKnown?Infinity:(x[k]!=null&&x[k]*1000<=x.t?x[k]*1000+ageLimit:-Infinity)
 for(const x of rows){
   x.tempExpiry=expiry(x,'roomReport');x.rhExpiry=expiry(x,'humidityReport')
   if(x.temp!=null&&x.tempExpiry<=x.t){x.temp=null;x.roomGap=true}
   if(x.rh!=null&&x.rhExpiry<=x.t){x.rh=null;x.rhGap=true}
 }

 const out=[]
 // Split at each real report deadline, preserving status/plan/target lanes.
 // No poll can extend a curve after its sensor's precision age.
 const emit=row=>{
   const ds=row.display
   const deadlines=[row.tempExpiry,row.rhExpiry,...[ds?.room,ds?.humidity,...Object.values(ds?.thermostats||{})].map(v=>num(v?.report)!=null?v.report*1000+15*M:NaN)]
   const cuts=[row.from,...[...new Set(deadlines)].filter(t=>t>row.from&&t<row.to).sort((a,b)=>a-b),row.to]
   for(let i=0;i<cuts.length-1;i++){
     if(cuts[i+1]<=cuts[i])continue
     const roomGap=row.roomGap||(row.temp!=null&&cuts[i]>=row.tempExpiry)
     const rhGap=row.rhGap||(row.rh!=null&&cuts[i]>=row.rhExpiry)
     out.push({...row,from:cuts[i],to:cuts[i+1],temp:roomGap?null:row.temp,rh:rhGap?null:row.rh,
       roomGap,rhGap,begin:roomGap?null:row.begin,hit:roomGap?null:row.hit,
       changes:i?[]:row.changes,sourceChange:i?false:row.sourceChange})
   }
 }
 let prev=null,begin=null,hit=null
 for(let i=0;i<rows.length;i++){
  const x=rows[i],next=rows[i+1],stop=Math.min(now,x.t+gap,next?.t??now)
  const linked=prev&&x.t-prev.t<=gap&&prev.status&&x.status
  let changes=[]
  if(linked)for(const k of keys){
   if(x[k]!=null&&prev[k]!=null&&prev[k]!==x[k])changes.push({k,old:prev[k],value:x[k],manual:x.proof===k})
  }
  const independent=x.quality==='external'
  if(!linked||prev.src!==x.src||prev.quality!==x.quality||!independent||x.temp==null||x.plan!==prev.plan){
   begin=linked&&independent&&prev.quality===x.quality&&x.src&&x.src===prev.src&&prev.temp!=null&&x.plan!=null&&prev.plan!=null&&x.plan>prev.plan&&x.temp!=null&&x.temp<x.plan?x.t:null
   hit=null
  }
  if(begin!=null&&hit==null&&x.temp>=x.plan)hit=x.t
  if(stop>start&&stop>x.t){
   const from=Math.max(start,x.t)
   const cut=Number.isFinite(x.next)?Math.max(from,Math.min(stop,x.next)):stop
   const row={...x,from,to:cut,begin,hit,changes,sourceChange:!!(linked&&prev.src!==x.src)}
   if(cut>from)emit(row)
   if(cut<stop)emit({...row,from:cut,to:stop,plan:null,name:'',hit:null,begin:null,
    changes:cut===from?changes:[]})
  }
  prev=x
 }
 const last=rows.at(-1), active=last&&now-last.t<gap&&last.status
 let until=active&&last.next>now?Math.min(end,last.next):now
 const blocks=Array.isArray(future)?future.map(b=>({from:iso(b?.start),to:iso(b?.end),plan:heat(b?.target),name:b?.name||'Plan'})).filter(b=>b.plan!=null&&b.to>b.from&&b.to>now&&b.from<end).sort((a,b)=>a.from-b.from):[]
 if(active&&last.plan!=null&&until>now&&!blocks.some(b=>b.from<until))
  out.push({from:now,to:until,plan:last.plan,name:last.name,future:true,enabled:last.enabled})
 if(active)for(const b of blocks){
  if(blocks.some(q=>q!==b&&q.from<b.to&&q.to>b.from))continue
  out.push({...b,from:Math.max(now,b.from),to:Math.min(end,b.to),future:true,enabled:last.enabled})
 }
 return out
}
// Only the visual layer uses cached HA values. model/report remain precision analysis.
function displayRows(rows,devices){
 return rows.map(r=>{
   if(r.future||!r.display)return r
   const d={...r,displayQuality:{},displayMeta:{}}
   const assign=(key,v,min,max)=>{
     d[key]=v?.status==='available'?bounded(v.value,min,max):null
     const stamp=num(v?.report),valid=stamp!=null&&stamp*1000<=r.t
     d.displayQuality[key]=d[key]==null?(v?.status||'unconfigured'):!valid?'unknown':r.from-stamp*1000>=15*M?'old':'recent'
     d.displayMeta[key]={entity:v?.entity,report:valid?stamp:null}
   }
   assign('temp',r.display.room,-10,55)
   assign('rh',r.display.humidity,0,100)
   devices.forEach((v,i)=>assign('a'+i,r.display.thermostats?.[v.id],-10,55))
   return d
 })
}
function displayStatus(row,key,t){
 const status=row?.displayQuality?.[key]
 if(!status)return ''
 if(status==='unavailable')return 'Nicht verfügbar'
 if(status==='invalid')return 'Ungültiger Wert'
 if(status==='unconfigured')return 'Nicht zugeordnet'
 const stamp=row.displayMeta?.[key]?.report
 if(status==='unknown'||stamp==null)return 'Meldealter unbekannt'
 const minutes=Math.max(0,Math.floor((t-stamp*1000)/M))
 return (status==='old'?'Letzter HA-Wert · älter: ':'HA-Meldung vor ')+minutes+' min'
}
function parts(rows,k){
 let list=[]
 for(const x of rows){
  const v=x[k],last=list.at(-1)
  if(v==null)continue
  const tag=JSON.stringify([v,x.future,k==='plan'?x.name:null,k==='plan'?x.enabled:null])
  if(last&&last.to===x.from&&last.tag===tag)last.to=x.to
  else list.push({from:x.from,to:x.to,v,tag,future:x.future})
 }
 return list
}

function humidity(raw,start,end,gap){
 const list=raw.map(r=>({t:iso(r.last_updated),status:['unavailable','unknown'].includes(r.state)?'unavailable':'invalid',rh:r.attributes?.unit_of_measurement==='%'&&String(r.state).trim()?bounded(Number(r.state),0,100):null}))
 .filter(r=>Number.isFinite(r.t)).sort((a,b)=>a.t-b.t)
 return list.map((r,i)=>({...r,from:Math.max(start,r.t),to:Math.min(end,list[i+1]?.t??end),
   displayQuality:{rh:r.rh==null?r.status:'unknown'},displayMeta:{rh:{report:null}}})).filter(r=>r.to>r.from)
}
function board(rows,humid,devices,start,end,now,width,hidden){
 const w=Math.max(270,Math.round(width)),left=32,right=w-15
 const x=t=>left+(right-left)*(t-start)/(end-start)
 const text=(x,y,label,color='#b5c3cb',anchor='start')=>`<text x="${x}" y="${y}" fill="${color}" text-anchor="${anchor}">${esc(label)}</text>`
 let y=9,body='',grid=''
 const split=rows.some(r=>!r.future&&devices.some((_,i)=>r['s'+i]!==r.s0))
 const bars=[['status','Betriebszustand'],['plan','Heizplan'],...(split?devices:[devices[0]]).map((d,i)=>['s'+i,split||devices.length===1?'Soll · '+d.label:'Soll · alle Thermostate'])]
 for(const [k,label] of bars){
   body+=text(1,y+10,label,'#edf4f7');y+=17
   body+=`<rect x="${left}" y="${y}" width="${right-left}" height="22" fill="#303941"/>`
   for(const p of parts(rows,k)){
     const a=x(p.from),b=x(p.to),size=Math.max(.8,b-a)
     const color=k==='status'?(/fehlt|unavailable|fehler|ungültig/i.test(p.v)?'#ce5569':/Abkühl|Restwärme/i.test(p.v)?'#208477':/Aufheizung/i.test(p.v)?'#b86d39':'#4768aa'):p.v>=20?'#a95b2a':'#345f90'
     const caption=k==='status'?String(p.v):deg(p.v)
     body+=`<rect x="${a}" y="${y}" height="22" width="${size}" fill="${color}" ${p.future?'fill-opacity=".28" stroke="#ffcc82" stroke-dasharray="4 3"':''}><title>${esc(caption)}</title></rect>`
     if(size>caption.length*6.2+6)body+=text((a+b)/2,y+15,caption,'white','middle')
   }
   y+=32
 }
 const curves=[['temp','#49d9ed'],...devices.map((d,i)=>['a'+i,d.color]),['plan','#b3bdc7']]
 function graph(source,series,title,height,step){
   body+=text(1,y+13,title,'#edf4f7');y+=27
   let lo=Infinity,hi=-Infinity
   for(const r of source)for(const [k] of series)if(r[k]!=null){lo=Math.min(lo,r[k]);hi=Math.max(hi,r[k])}
   if(!isFinite(lo)){body+=text(left,y+23,'Keine Messdaten');y+=57;return}
   lo=Math.floor((lo-.4)/step)*step;hi=Math.ceil((hi+.4)/step)*step
   if(hi-lo<3*step){hi+=step;lo-=step}
   const yy=v=>y+height*(hi-v)/(hi-lo)
   for(let v=lo;v<=hi;v+=step*Math.max(1,Math.ceil((hi-lo)/step/7))){
     body+=text(left-5,yy(v)+4,v,'#a8b8c5','end')+`<path stroke="#33414b" d="M${left} ${yy(v)}H${right}"/>`
   }
   for(const [k,color] of series){
     if(hidden.has(k))continue
     const paths={solid:'',cached:''};let prev,mode
     for(const r of source){
       if(r[k]==null){prev=null;continue}
       const quality=r.displayQuality?.[k],style=['old','unknown'].includes(quality)?'cached':'solid'
       const connect=prev&&mode===style&&prev.to===r.from&&(k!=='temp'||(prev.displayMeta?.temp?.entity||prev.src)===(r.displayMeta?.temp?.entity||r.src))
       paths[style]+=(connect?'V'+yy(r[k]):'M'+x(r.from)+' '+yy(r[k]))+'H'+x(r.to)
       prev=r;mode=style
     }
     for(const [style,path] of Object.entries(paths))if(path)body+=`<path fill="none" stroke="${color}" stroke-width="${k==='temp'?2.7:1.9}" ${style==='cached'?'stroke-dasharray="3 4" opacity=".8"':k==='plan'?'stroke-dasharray="6 4"':''} d="${path}"/>`
   }
   y+=height+23
 }
 graph(rows,curves,'Temperatur · °C',177,2)
 graph(humid,[['rh','#58d69c']],'Relative Luftfeuchtigkeit · %',106,10)
 const stride=w<480?4:2
 for(let t=start;t<=end;t+=H){
   const hour=t===end?24:Number(clock(t).slice(0,2))
   if(hour%stride)continue
   grid+=`<path stroke="#303b44" d="M${x(t)} 0V${y-12}"/>`+text(x(t),y+3,String(hour).padStart(2,'0'),'#b9c9d4','middle')
 }
 if(now>=start&&now<end)body+=`<path stroke="#64e3af" stroke-width="2" d="M${x(now)} 0V${y-12}"/>`
 return {x,left,right,html:`<svg viewBox="0 0 ${w} ${y+12}" width="100%" style="display:block;touch-action:pan-y;font:11px system-ui">${grid}${body}<path id="cursor" stroke="white" stroke-dasharray="3 3" d="M0 0V${y-12}"/></svg>`}
}
const css=`
:host{display:block;color:#edf4f7;font:14px/1.45 system-ui}
*{box-sizing:border-box}main{background:#12171c;border-radius:17px;padding:13px}
h2,h3{margin:0;font-size:20px}h3{font-size:15px}small,.hint{color:#afc0cc;font-size:12px}
section,details{margin-top:12px;padding:12px;background:#1c242b;border-radius:12px}
nav,.flex{display:flex;align-items:center;gap:6px;flex-wrap:wrap;justify-content:space-between}
input,button{accent-color:#49d9ed;color:inherit;background:#28343e;border:1px solid #41515f;border-radius:10px;padding:8px;font:inherit;color-scheme:dark;cursor:pointer;min-height:36px}
button:disabled{opacity:.35}nav{margin:9px 0}input[type=range]{width:100%;margin:2px 0;padding:0}
#values{display:grid;grid-template-columns:repeat(auto-fit,minmax(103px,1fr));gap:5px;margin:6px 0}
#values div{padding:7px;background:#27333d;border-radius:9px;overflow-wrap:anywhere}
strong{font-size:18px;display:block}#legend{display:flex;flex-wrap:wrap;gap:5px;margin-bottom:10px}
#legend button{font-size:12px;border-radius:20px}button[aria-pressed=false]{opacity:.55;text-decoration:line-through}
#notice{color:#ffcb84}#detail,#events{overflow-wrap:anywhere}#events{max-height:270px;overflow:auto}
#events button{display:block;text-align:left;width:100%;background:none;border:0;border-bottom:1px solid #394550;font-size:13px}
summary{cursor:pointer}#time{color:#69deef;font-weight:bold}p{margin:6px 0}
`

function warmLines(w,devices){
 if(!w?.start)return [w?.result||'']
 const at=t=>clock(t*1000,zone,true)
 const output=[(w.planned?'Absenkung → Komfort':'Gemeinsamer Sollwertwechsel · Ursache unbekannt')+' · '+at(w.start),
   deg(w.initial)+' im Raum · Ziel '+deg(w.target)+' · '+w.result]
 for(const d of devices)if(w.ack?.[d.id])output.push(d.label+' · Soll gemeldet '+at(w.ack[d.id]))
 if(w.all_at)output.push('Alle passend nach '+decimal((w.all_at-w.start)/60)+' min · Raum '+deg(w.at_ack))
 if(w.heating_at)output.push('Erste Heizmeldung bei passendem Soll · '+at(w.heating_at))
 if(w.hit)output.push('Ziel '+at(w.hit)+' · '+deg(w.final)+' · '+decimal(w.minutes)+' min ab Wechsel')
 if(w.after_ack_min!=null)output.push(decimal(w.after_ack_min)+' min ab gemeinsamer Sollwertmeldung')
 if(w.outside_start!=null)output.push('Außen beim Start · '+deg(w.outside_start))
 return output
}
function report(rows,humid,devices,start){
 const events=[],cycles=[],summary=[]
 const event=(t,msg)=>events.push([t,msg])
 let prev,cycle
 for(const r of rows){
   if(r.future)continue
   const linked=prev&&prev.to===r.from
   if(!linked||prev.status!==r.status)event(r.from,r.status||'Analyse nicht verfügbar')
   if(r.sourceChange&&r.t>=start)event(r.from,'Messquelle gewechselt · '+r.src)
   if(r.t>=start)for(const c of r.changes)event(r.from,devices[Number(c.k.slice(1))].label+' · '+deg(c.old)+' → '+deg(c.value)+(c.manual?' · manuell bestätigt':' · Quelle unbekannt'))
   if(r.comfort&&r.comfort.mode!==prev?.comfort?.mode&&r.comfort.request!=null)
     event(r.from,r.comfort.mode+' · '+r.comfort.reason+' · '+deg(r.comfort.request))
   const w=r.warm
   if(w?.start){
     if(w.start*1000>=start&&w.start!==prev?.warm?.start)event(w.start*1000,'Messbeginn · '+deg(w.initial)+' → '+deg(w.target))
     if(w.end*1000>=start&&w.end!==prev?.warm?.end){
       const msg=w.result+(w.minutes!=null?' · '+decimal(w.minutes)+' min ab Wechsel':'')+(w.after_ack_min!=null?' · '+decimal(w.after_ack_min)+' min ab gemeinsamer Meldung':'')
       event(w.end*1000,msg)
       summary.push(clock(w.end*1000)+' · '+msg)
     }
   }
   if(!w&&r.hit!=null&&r.begin>=start&&r.hit!==prev?.hit)event(r.hit,'Aus Planverlauf abgeleitet · Ziel '+deg(r.plan)+' erreicht nach '+Math.round((r.hit-r.begin)/M)+' min ab Plananstieg')
   if(linked&&prev.plan!=null&&r.plan!=null&&r.plan<prev.plan&&r.temp!=null&&r.src===prev.src){
     cycle={t:r.from,initial:r.temp,max:r.temp}
     cycles.push(cycle)
   }
   if(!linked||prev.src!==r.src||r.temp==null||r.plan==null||r.plan>prev.plan)cycle=null
   if(cycle)cycle.max=Math.max(cycle.max,r.temp)
   prev=r
 }
 for(const c of cycles)summary.push(clock(c.t)+' · Anstieg nach Absenkung bis '+deg(c.max)+' (+'+decimal(c.max-c.initial)+' K)')
 const rh=humid.filter(r=>r.rh!=null).map(r=>r.rh)
 summary.push('Luftfeuchte (HA-Anzeigewerte) · '+(rh.length?decimal(Math.min(...rh))+' bis '+decimal(Math.max(...rh))+' %':'keine Werte'))
 devices.forEach((d,i)=>{
   let total=0,time=0,out=0,n=0,last=null,known=false
   for(const r of rows){
     if(r.future)continue
     const duration=r.to-r.from,v=r['a'+i]
     if(v!=null&&r.temp!=null){total+=(v-r.temp)*duration;time+=duration}
     if(r['fault'+i]){
       if(last!==r.from){n++;event(r.from,d.label+' · nicht verfügbar')}
       out+=duration;last=r.to
     }
     if(v!=null||r['fault'+i])known=true
   }
   summary.push(d.label+' · Ø Abweichung '+(time?signed(total/time)+' K':'–')+(known?' · '+n+' Ausfallabschnitte ('+decimal(out/M)+' min)':' · keine Gerätedaten'))
 })
 return {events:events.sort((a,b)=>a[0]-b[0]),summary}
}
const decimal=v=>v.toFixed(1).replace('.',',')
const signed=v=>(v>0?'+':'')+decimal(v)
const tag='raumwaerme-tag'
class DayCard extends HTMLElement{
 constructor(){
   super();this.attachShadow({mode:'open'});this.hiddenKeys=new Set();this.seq=0
   this.q=s=>this.shadowRoot.querySelector(s)
   this.resize=new ResizeObserver(()=>{if(this.view)this.chart()})
 }
 setConfig(c){
   if(!/^sensor\.[a-z0-9_]+$/.test(c.entity)||c.humidity&&!/^sensor\.[a-z0-9_]+$/.test(c.humidity))throw Error('Analyse-Sensor und ggf. Feuchtesensor angeben.')
   const ids=c.thermostats??[c.left,c.right].filter(Boolean)
   if(!Array.isArray(ids)||ids.some(id=>!/^climate\.[a-z0-9_]+$/.test(id))||new Set(ids).size!==ids.length)throw Error('Thermostate eindeutig zuordnen.')
   this.c={...c,ids};this.gap=(c.max_gap_minutes>0&&c.max_gap_minutes<=60?Number(c.max_gap_minutes):15)*M
   this.selectDay(null)
 }
 set hass(h){this.h=h;if(this.isConnected&&this.c&&!this.loaded)this.load()}
 connectedCallback(){
   this.resize.observe(this);this.timer=setInterval(()=>{if(this.c&&this.h&&(!this.date||this.date===day(Date.now())))this.load()},60000)
   if(this.h&&this.c)this.load()
 }
 disconnectedCallback(){clearInterval(this.timer);this.resize.disconnect();this.seq++;this.loaded=false}
 getCardSize(){return 18}
 selectDay(d){
   this.date=d;this.pick=null;this.view=null;this.loaded=false;this.seq++
   if(this.h&&this.isConnected)this.load()
 }
 async load(){
   const token=++this.seq,c=this.c,now=Date.now(),today=day(now),date=this.date||today
   const start=midnight(date),end=midnight(shift(date,1)),stop=Math.min(end,now)
   if(this.view&&this.view.date!==date)this.pick=null
   this.loaded=true
   if(!this.view)this.shadowRoot.innerHTML=`<style>${css}</style><main>Tagesverlauf wird geladen …</main>`
   const warnings=[]
   let raw=[],rh=[]
   try{
     ;[raw,rh=[]]=await history(this.h,[c.entity,...(c.humidity?[c.humidity]:[])],start-this.gap,stop)
   }catch(e){warnings.push('Verlaufsabruf fehlgeschlagen. Verlauf und Berechtigung prüfen.')}
   if(token!==this.seq)return
   if(!raw.length)warnings.push('Kein gespeicherter Analyseverlauf für diesen Tag.')
   const live=this.h.states[c.entity]
   if(date===today){
     if(live)raw.push(live)
     else warnings.push('Analyse-Sensor fehlt.')
     if(c.humidity&&this.h.states[c.humidity])rh.push(this.h.states[c.humidity])
   }
   const ids=new Set(c.ids)
   for(const r of raw)for(const d of r.attributes?.thermostat_diagnostics||[])if(/^climate\.[a-z0-9_]+$/.test(d?.entity_id))ids.add(d.entity_id)
   const devices=[...ids].map((id,i)=>({id,label:c.labels?.[id]||(id===c.left?'Links':id===c.right?'Rechts':this.h.states[id]?.attributes?.friendly_name||id),color:palette[i%palette.length]}))
   const rows=model(raw.map(s=>sample(s,devices)),date===today?live?.attributes?.rw22_preview:[],start,stop,end,this.gap,devices.map((_,i)=>'s'+i))
   const visible=displayRows(rows,devices)
   const humid=c.humidity?humidity(rh,start,stop,this.gap):visible
   if(!humid.some(r=>r.rh!=null))warnings.push('Keine Luftfeuchte verfügbar.')
   if(!visible.some(r=>r.temp!=null))warnings.push('Kein Messwert des externen Raumfühlers.')
   if(visible.some(r=>Object.values(r.displayQuality||{}).some(v=>v==='old'||v==='unknown')))warnings.push('Gestrichelt · HA-Wert älter oder Meldealter unbekannt; keine frische Lernprobe.')
   if(rows.some(r=>!r.display&&(r.roomGap||(!c.humidity&&r.rhGap))))warnings.push('Dev023-Altdaten · ausgeblendete Werte nicht rekonstruiert.')
   if(rows.some(r=>!r.future&&!r.reportsKnown&&(r.temp!=null||(!c.humidity&&r.rh!=null))))warnings.push('Ältere Verlaufseinträge: tatsächliches Meldealter unbekannt.')
   if(!devices.length)warnings.push('Keine Thermostatdiagnosen verfügbar.')
   if(!rows.some(r=>r.plan!=null))warnings.push('Keine Planwerte gespeichert.')
   if(end-start!==24*H)warnings.push('Zeitumstellung · '+(end-start)/H+' Stunden. Ortszeit mit Zeitzone beim Antippen.')
   this.view={rows:visible,precisionRows:rows,humid,devices,start,end,now,date,stop}
   const {events,summary}=report(rows,humid,devices,start)
   for(const [key,label] of [['temp','Raumfühler'],...devices.map((d,i)=>['a'+i,d.label]),['rh','Luftfeuchte']]){
     const source=key==='rh'?humid:visible
     const mins=quality=>source.filter(r=>!r.future&&r.displayQuality?.[key]===quality).reduce((n,r)=>n+(r.to-r.from)/M,0)
     const old=mins('old'),missing=mins('unavailable'),unknown=mins('unknown')
     if(old||missing||unknown)summary.push(label+' · ältere HA-Werte '+decimal(old)+' min · Meldealter unbekannt '+decimal(unknown)+' min · nicht verfügbar '+decimal(missing)+' min')
   }
   const opened=this.q('details')?.open,scroll=this.q('#events')?.scrollTop||0
   const keys=[['temp','Raumfühler','#49d9ed'],...devices.map((d,i)=>['a'+i,d.label,d.color]),['plan','Sollwert','#c7d2dc']]
   this.shadowRoot.innerHTML=`<style>${css}</style><main>
   <small>RAUMWÄRME · TAGESANALYSE</small><h2>${esc(c.title||live?.attributes?.friendly_name||'Raum')}</h2>
   <nav><button id="back" aria-label="Vortag">‹</button><input id="date" type="date" aria-label="Datum" value="${date}" max="${today}"><button id="forward" ${date===today?'disabled':''} aria-label="Folgetag">›</button><button id="today">Heute</button><button id="reload" aria-label="Neu laden">↻</button></nav>
   <div id="notice">${warnings.join(' ')}</div>
   <section><div class="flex"><h3>Messwerte</h3><span id="time"></span></div>
   <input type="range" min="0" max="${(end-start)/M}" id="slider" aria-label="Uhrzeit">
   <div id="values"></div><div id="detail"></div></section>
   <section><div id="legend">${keys.map(([key,label,color])=>`<button data-key="${key}" style="color:${color}" aria-pressed="${!this.hiddenKeys.has(key)}">● ${esc(label)}</button>`).join('')}</div>
   <div id="board"></div><small>Grün senkrecht · jetzt &nbsp; Weiß · Auswahl<br>Gestrichelter Block · Vorschau &nbsp; Gestrichelte Messlinie · alter HA-Wert / Alter unbekannt<br>Lücke · kein darstellbarer Wert</small></section>
   <section><h3>Tagesauswertung</h3>${summary.map(v=>`<p>${esc(v)}</p>`).join('')}<small>Nur erfasste Zeiträume · Abweichung zum Raumfühler aus Präzisionsdaten, zeitlich gewichtet</small></section>
   <details ${opened?'open':''}><summary>Aktivität (${events.length})</summary><div id="events">${events.map(([t,msg])=>`<button data-at="${t}">${clock(t)} · ${esc(msg)}</button>`).join('')}</div></details></main>`
   const q=this.q
   q('#events').scrollTop=scroll
   q('#events').onclick=e=>{if(e.target.dataset.at){this.choose(+e.target.dataset.at);q('#values').scrollIntoView?.({block:'nearest',behavior:'smooth'})}}
   q('#date').onchange=e=>{const d=e.target.value;if(d&&d<=today)this.selectDay(d)}
   q('#back').onclick=()=>this.selectDay(shift(date,-1))
   q('#forward').onclick=()=>this.selectDay(shift(date,1))
   q('#today').onclick=()=>this.selectDay(null)
   q('#reload').onclick=()=>{q('#reload').disabled=true;q('#notice').textContent='Verlauf wird geladen …';this.load()}
   q('#slider').oninput=e=>this.choose(start+Number(e.target.value)*M)
   q('#legend').onclick=e=>{
     const k=e.target.dataset.key;if(!k)return
     if(this.hiddenKeys.has(k))this.hiddenKeys.delete(k);else this.hiddenKeys.add(k)
     e.target.setAttribute('aria-pressed',String(!this.hiddenKeys.has(k)));this.chart()
   }
   this.chart()
 }
 chart(){
   const {rows,humid,devices,start,end,now}=this.view,box=this.q('#board')
   const g=board(rows,humid,devices,start,end,now,box.clientWidth,this.hiddenKeys)
   box.innerHTML=g.html;this.geom=g
   const select=e=>{
     const r=box.getBoundingClientRect(),u=(e.clientX-r.left)*(g.right+15)/r.width
     this.choose(start+(end-start)*Math.max(0,Math.min(1,(u-g.left)/(g.right-g.left))))
   }
   box.onpointerdown=e=>{box.setPointerCapture(e.pointerId);select(e)}
   box.onpointermove=e=>{if(box.hasPointerCapture(e.pointerId))select(e)}
   this.show()
 }
 choose(t){this.pick=t;this.show()}
 show(){
   const {rows,humid,devices,start,end,now,stop}=this.view,q=this.q
   const t=this.pick??Math.max(start,stop-1),u=Math.min(end-1,t)
   const at=r=>r.from<=u&&u<r.to
   const r=rows.find(at),hrow=humid.find(at),rh=hrow?.rh
   q('#cursor').setAttribute('transform','translate('+this.geom.x(t)+' 0)')
   q('#slider').value=Math.floor((t-start)/M)
   q('#time').textContent=t===end?'24:00':clock(t,zone,end-start!==24*H)
   const card=(label,v,color,quality)=>`<div><small>${esc(label)}</small><strong style="color:${color}">${esc(v)}</strong>${quality?`<small>${esc(quality)}</small>`: ''}</div>`
   q('#values').innerHTML=card('Raumfühler',deg(r?.temp),'#49d9ed',displayStatus(r,'temp',u))+devices.map((d,i)=>card(d.label,deg(r?.['a'+i]),d.color,displayStatus(r,'a'+i,u))).join('')+card('Luftfeuchte',rh==null?'–':decimal(rh)+' %','#58d69c',displayStatus(hrow,'rh',u))
   const lines=[]
   if(!r)lines.push(u>=now?'Keine weitere Vorschau vorhanden':'Keine Analysewerte zu dieser Zeit')
   else{
     const p=parts(rows,'plan').find(at)
     if(p)lines.push((r.future?'Vorschau · ':'')+r.name+' · '+clock(p.from)+'–'+(p.to===end?'24:00':clock(p.to))+' · '+deg(r.plan)+(r.enabled?'':' · Steuerung nicht bestätigt'))
     if(!r.future){
       lines.push(r.status||'Keine Statusmeldung')
       if(r.src)lines.push('Regelquelle · '+r.src)
       if(r.roomGap)lines.push('Raumfühler · Präzisionsmessung fehlt oder zu alt')
       if(!this.c.humidity&&r.rhGap)lines.push('Luftfeuchte · Präzisionsmessung fehlt oder zu alt')
       if(!r.reportsKnown&&r.temp!=null)lines.push('Historisches Meldealter des Raumfühlers unbekannt')
       devices.forEach((d,i)=>{
         const v=r['a'+i],s=r['s'+i]
         const precise=this.view.precisionRows?.find(at)||(!r.display?r:null)
         const delta=precise?.['a'+i]!=null&&precise.temp!=null?' · '+signed(precise['a'+i]-precise.temp)+' K':''
         const match=s==null?'keine Rückmeldung':r.plan==null?'ohne Planvergleich':s===r.plan?'wie geplant':'abweichend'
         const first=p&&rows.find(v=>v.from>=p.from&&v.from<=u&&v['s'+i]===p.v)
         lines.push(d.label+' · Soll '+deg(s)+' · '+match+delta+(first?' · erstmals passend um '+clock(first.from):''))
       })
       const c=r.comfort
       if(c){
         lines.push('Adaptive Komfortregelung · '+c.mode,c.reason)
         if(c.request!=null)lines.push('Berechneter Gerätesollwert · '+deg(c.request))
         if(c.slope!=null)lines.push('Raumtrend · '+signed(c.slope)+' K/h')
         if(c.remaining!=null){
           const due=r.t+c.remaining*M
           lines.push('Abkühlzeit bis zur Untergrenze ca. '+decimal(c.cool_minutes)+' min · rechnerischer Zeitpunkt '+clock(due,zone,true))
         }
         if(c.samples)lines.push('Vergleichbare Beobachtungen · Nachwärme '+c.samples[0]+' · Verzögerung '+c.samples[1]+' · Abkühlung '+c.samples[2])
         if(c.rise!=null)lines.push('Nachwärme +'+decimal(c.rise)+' K')
         if(c.delay!=null)lines.push('Reaktionszeit '+decimal(c.delay)+' min')
         if(c.cooling!=null)lines.push('Abkühlung '+decimal(c.cooling)+' K/h')
       }
       if(r.warm)lines.push(...warmLines(r.warm,devices))
       else if(r.hit!=null&&r.begin>=start)lines.push('Aus Planverlauf abgeleitet · Ziel um '+clock(r.hit)+' erreicht · '+Math.round((r.hit-r.begin)/M)+' min')
     }
   }
   q('#detail').innerHTML=lines.map(s=>`<p>${esc(s)}</p>`).join('')
 }
}
if(!customElements.get(tag)){
 customElements.define(tag,DayCard)
 ;(window.customCards??=[]).push({type:tag,name:'Raumwärme · Tagesanalyse',description:'Kalendertag mit Raumfühler, Thermostaten und Luftfeuchte',preview:false})
}
})()


;(()=>{
const tag='raumwaerme-diagnose';if(customElements.get(tag))return;
const esc=v=>String(v??'–').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';');
const n=(v,u='')=>Number.isFinite(v)?v.toLocaleString('de-DE',{maximumFractionDigits:2})+(u?' '+u:''):'–';
const on=v=>v===true?'Ein':v===false?'Aus':'–';
class DiagnosticCard extends HTMLElement{
 setConfig(c){if(!c||typeof c.entity!=='string')throw Error('Raumwärme-Analyse auswählen');this.cfg=c;this.draw()}
 set hass(h){this.h=h;this.draw()}
 getCardSize(){return 8}
 draw(){if(!this.cfg||!this.h)return;let state=this.h.states[this.cfg.entity],a=state?.attributes||{};if(!this.shadowRoot)this.attachShadow({mode:'open'});const row=(l,v)=>`<div class="row"><span>${esc(l)}</span><strong>${esc(v)}</strong></div>`;const card=(title,body)=>`<section><h2>${esc(title)}</h2>${body}</section>`;
 const unavailable=!state||['unknown','unavailable'].includes(state.state)||a.raumwaerme_analysis!==true;
 const devices=Array.isArray(a.thermostat_diagnostics)?a.thermostat_diagnostics:[];
 const mold=a.mold_enabled===true;const ages=a.mold_source_ages_seconds||{};
 const warm=a.rw23_warmup||{},comfort=a.rw23_comfort||{};
 const profiles=a.sensor_freshness||{};const profName={th01_mt400:'TH01/MT400',ikea_timmerflotte:'IKEA TIMMERFLOTTE',unknown:'Unbekannt'};
 this.shadowRoot.innerHTML=`<ha-card><style>:host{display:block;color:var(--primary-text-color,#243746)}ha-card{padding:16px}h1{font-size:21px;margin:0 0 6px}h2{font-size:16px;margin:0 0 8px}p{margin:6px 0}section{border:1px solid var(--divider-color,#dce2e7);border-radius:10px;padding:12px;min-width:0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:10px;margin-top:12px}.row{display:flex;justify-content:space-between;align-items:baseline;gap:12px;border-top:1px solid var(--divider-color,#edf0f2);padding:6px 0;font-size:14px}.row span{color:var(--secondary-text-color,#516575)}.row strong{text-align:right;overflow-wrap:anywhere;max-width:60%;font-weight:550}.big{font-size:25px;font-weight:650}.note{font-size:13px;color:var(--secondary-text-color,#516575)}.warn{color:var(--warning-color,#a95b18)}@media(max-width:400px){ha-card{padding:10px}}</style><h1>Raumwärme · Diagnose</h1>${unavailable?'<p>Analyse nicht verfügbar.</p>':`
 <p class="note">${esc(a.friendly_name||this.cfg.entity)} · ${esc(a.program_version||'Backend-Version unbekannt')}</p><p class="big">${esc(state.state)}</p><div class="grid">
 ${card('Raumtemperatur',row('Aktueller Wert',n(a.indoor_temperature,'°C'))+row('Externer Fühler',n(a.external_indoor_temperature,'°C'))+row('Thermostate (Mittel)',n(a.thermostat_indoor_temperature,'°C'))+row('Messquelle',a.indoor_source)+row('Datenqualität',a.indoor_quality)+(a.indoor_warning?`<p class="warn">${esc(a.indoor_warning)}</p>`:''))}
 ${card('Sensoren',Object.entries(profiles).map(([role,p])=>row(this.h.states[p.entity_id]?.attributes?.friendly_name||p.entity_id||role,`${n(Number.isFinite(p.age_seconds)?p.age_seconds/60:null,'min')}/${n(Number.isFinite(p.max_age_seconds)?p.max_age_seconds/60:null,'min')} · ${profName[p.profile]||'Manuell'}`)+(p.warning?`<p class="warn note">${esc(p.warning)}</p>`:'')).join('')||'<p class="note">Keine Profilinformationen vorhanden.</p>')}
 ${card('Heizkörper',row('Synchronisation',on(a.sync_enabled))+row('Status',a.sync_status)+devices.map((d,i)=>row(this.h.states[d.entity_id]?.attributes?.friendly_name||`Heizkörper ${i+1}`,`${n(d.actual,'°C')} / Soll ${n(d.heat_target,'°C')} · ${d.action==='heating'?'Heizen':d.action==='idle'?'Ruhe':'Aktivität unbekannt'}`)).join(''))}
 ${card('Heizplan',row('Zeitsteuerung',on(a.schedule_control_enabled))+row('Phase',a.schedule_phase)+row('Plan-Sollwert',n(a.schedule_target,'°C'))+row('Planstatus',a.schedule_control_status))}
 ${card('Aufheizung und Komfort',row('Aufheizmessung',warm.result)+row('Starttemperatur',n(warm.initial,'°C'))+row('Ziel',n(warm.target,'°C'))+row('Messdauer',n(warm.minutes,'min'))+row('Adaptive Regelung',comfort.mode)+(comfort.reason?`<p class="note">${esc(comfort.reason)}</p>`:''))}
 ${card('Schimmelschutz',row('Überwachung',on(mold))+(mold?row('Status',a.mold_status)+row('Raumluftfeuchte',n(a.mold_indoor_humidity,'%'))+row('Wandtemperatur',n(a.mold_wall_temperature,'°C'))+row('Oberflächenfeuchte',n(a.mold_wall_rh,'%'))+row('Taupunkt',n(a.mold_dew_point,'°C'))+(a.mold_message?`<p>${esc(a.mold_message)}</p>`:'')+Object.entries(ages).map(([k,v])=>row(this.h.states[k]?.attributes?.friendly_name||k,n(Number.isFinite(v)?v/60:null,'min alt'))).join(''):''))}
 </div>`}</ha-card>`;
 }
}
customElements.define(tag,DiagnosticCard);(window.customCards??=[]).push({type:tag,name:'Raumwärme · Diagnose',description:'Übersicht der aktuellen Messquellen, Heizungsanalyse und Schimmelschutzdiagnose',preview:false});
})()

// H03: enhance only the Raumwärme weekedit step. All writes stay in HA's flow.
;(()=>{
 if(typeof document==="undefined" || window.__rwH03) return;
 window.__rwH03=true;
 const keys="mon tue wed thu fri sat sun".split(" ").map(d=>"schedule_"+d);
 const days="Montag Dienstag Mittwoch Donnerstag Freitag Samstag Sonntag".split(" ");
 const esc=s=>String(s??"").replace(/[&<>"']/g,c=>"&#"+c.charCodeAt(0)+";");
 const clock=m=>[Math.floor(m/60),m%60].map(n=>String(n).padStart(2,"0")).join(":");
 const mins=t=>Number(t.slice(0,2))*60+Number(t.slice(3));
 const rows=s=>s.trim()?s.split(",").map(x=>x.trim().split(/\s*[-–]\s*/)):[];
 const profiles=["rw_p0","rw_p1","rw_p2","rw_p3"];
 const labels=["Morgens am Arbeitstag","Morgens am freien Tag","Abends vor Arbeitstag","Abends vor freiem Tag"];
 function expanded(d){
   if(d.rw_mode!=="work")return d;
   const week={...d},work=i=>d.rw_days.includes(String(i%7));
   keys.forEach((key,i)=>{
     week[key]=[d[profiles[work(i)?0:1]],d[profiles[work(i+1)?2:3]]].map(v=>v.trim()).filter(Boolean).join(", ");
   });
   return week;
 }
 function parse(source){
   if(source.rw_mode==="work"){
     for(const [i,p] of profiles.entries()){
       try{parse(Object.fromEntries(keys.map((k,j)=>[k,j===0?source[p]:""])))}
       catch{throw Error(labels[i]+" · Zeiten prüfen.")}
     }
   }
   const d=expanded(source);
   const spans=keys.map(()=>[]);
   keys.forEach((key,i)=>{
     const periods=rows(d[key]);
     if(periods.length>12)throw Error(days[i]+" · maximal zwölf Heizzeiten");
     for(const pair of periods){
       const [a,b]=pair, valid=t=>/^([01]\d|2[0-3]):[0-5]\d$/.test(t);
       if(pair.length!==2||!valid(a)||(!valid(b)&&b!=="24:00")||a===b)
         throw Error(days[i]+" · Uhrzeiten prüfen, z. B. 06:07-08:30");
       const x=mins(a),y=mins(b);
       spans[i].push([x,y<x?1440:y]);
       if(y<x&&y)spans[(i+1)%7].push([0,y]);
     }
   });
   spans.forEach((list,i)=>{
     list.sort((a,b)=>a[0]-b[0]);
     if(list.some(([x],j)=>j&&list[j-1][1]>x))throw Error(days[i]+" · Heizzeiten überschneiden sich. Auch den Vortag prüfen.");
   });
   return spans;
 }
 const opt=(v,label,sel)=>`<option value="${esc(v)}" ${sel===v?'selected':''}>${esc(label)}</option>`;
 function timeSelect(t,j,k){
   const times=Array.from({length:96+k},(_,n)=>clock(n*15));
   if(!times.includes(t))times.push(t);
   return `<label>${k?"Bis":"Von"}<select data-time="${j},${k}">${times.sort().map(x=>opt(x,x,t)).join("")}</select></label>`;
 }
 function temperature(d,k,label){
   return `<label>${label} · °C<select data-field="${k}">${Array.from({length:51},(_,i)=>{
      const t=((i+10)/2).toFixed(1);return opt(t,t.replace(".",","),d[k]);
   }).join("")}</select></label>`;
 }
 const css=`<style>
 :host{display:block;color:var(--primary-text-color,#202d37);font:15px/1.35 system-ui;min-width:0;container-type:inline-size}
 *{box-sizing:border-box}button,input,select{font:inherit;color:inherit;min-width:0;max-width:100%;border:1px solid var(--divider-color,#abbcc7);background:var(--card-background-color,#fff);border-radius:10px;min-height:44px;padding:8px}
 button{cursor:pointer;font-weight:550;touch-action:manipulation}button:disabled{opacity:.55}
 input,select{display:block;width:100%;margin-top:4px;font-size:16px}
 :focus-visible{outline:3px solid #009eb0;outline-offset:1px}label,small{display:block;font-size:13px;font-weight:500;overflow-wrap:anywhere}
 .flex{display:flex;gap:7px;flex-wrap:wrap;align-items:end;margin:8px 0}.flex>*{flex:1 1 0;min-width:0}
 .on{background:#006b70;color:white;border-color:#006b70}
 .line{display:grid;grid-template-columns:6.4em minmax(0,1fr);align-items:center;width:100%;text-align:left;padding:6px 4px;border:1px solid transparent;gap:4px}
 button.line{border-bottom-color:var(--divider-color,#adbcc6);border-radius:0;background:transparent;min-height:52px}
 button.line[aria-expanded=true]{border:2px solid #008b92;border-radius:10px;padding:5px 3px}
 .scale{display:flex;justify-content:space-between;font-size:12px;font-variant-numeric:tabular-nums;margin:0 -6px}
 .track{display:block;position:relative;background:#b1ccdf;height:16px;border-radius:5px;overflow:hidden;margin-bottom:3px}
 .track i{position:absolute;background:#ed922e;top:0;bottom:0}.track:after{content:"";position:absolute;inset:0;background:repeating-linear-gradient(90deg,transparent 0,transparent calc(25% - 1px),#293f5940 calc(25% - 1px),#293f5940 25%)}
 section{padding:9px;background:rgba(95,150,160,.11);border-radius:10px;margin:6px 0}
 .flex .del{flex:0 0 42px;font-size:20px}.targets{display:flex;flex-wrap:wrap;gap:4px;margin:8px 0}
 .targets button{min-width:42px;flex:auto}p{margin:8px 0}aside{font-weight:bold;font-size:13px;color:var(--error-color,#b3341a)}
 .hint{font-size:13px;margin:8px 0}.link{border:none;background:none;text-decoration:underline;font-size:13px}
 @container(max-width:350px){.line{grid-template-columns:5.9em minmax(0,1fr);font-size:13px}.flex{gap:4px}button,input,select{padding:5px}section{padding:5px}}
 </style>`;
 function data(form){
   const schema=form.schema;
   if(!Array.isArray(schema)||!schema.some(f=>f.name==="rw_h03_next"))return;
   const d={};
   for(const k of ["name","comfort","setback","rw_h03_next","rw_mode","rw_days",...profiles,...keys]){
     const f=schema.find(x=>x.name===k);
     if(!f)return;
     const v=form.data?.[k]??f.description?.suggested_value??f.default;
     d[k]=k==="rw_days"?(Array.isArray(v)?v.map(String):[]):String(v??"");
   }
   if(!d.comfort||!d.setback)return;
   for(const k of ["comfort","setback"]){
     if(!Number.isInteger(2*Number(d[k]))||+d[k]<5||+d[k]>30)return;
     d[k]=Number(d[k]).toFixed(1);
   }
   if(d.rw_h03_next==="advanced"||d.rw_h03_next==="back")d.rw_h03_next="review";
   return d;
 }
 function mount(form,step,initial){
   const host=document.createElement("div"),root=host.attachShadow({mode:"open"});
   let d={...initial},day=-1,targets=new Set(),literal=false,dirty=false;
   const returned=initial.rw_h03_next==="new"||!!step.step?.description_placeholders?.info?.trim();
   dirty=returned;
   const work=()=>d.rw_mode==="work";
   const key=()=>work()?profiles[day]:keys[day];
   const fresh=()=>d.rw_h03_next==="new";
   const active=()=>form.isConnected&&step.step?.step_id==="weekedit"&&form.schema?.some(f=>f.name==="rw_h03_next");
   const dispose=()=>{host.remove();form.style.display=old};
   const old=form.style.display;
   function sync(){
     if(!active())return;
     form.dispatchEvent(new CustomEvent("value-changed",{bubbles:true,composed:true,detail:{value:{...form.data,...d}}}));
   }
   function detail(){
     const val=d[key()],pairs=rows(val);
     const manual=literal||pairs.some(p=>p.length!==2||p.some(x=>!/^\d\d:\d\d$/.test(x)));
     return `<section><b>${work()?labels[day]:days[day]}</b>
       ${manual?`<label>Heizzeiten · mit Komma trennen<input data-field="${key()}" placeholder="06:07-08:30, 15:00-20:00" value="${esc(val)}"></label>`:
       pairs.map(([a,b],j)=>`<div class="flex">${timeSelect(a,j,0)}${timeSelect(b,j,1)}<button class="del" data-del="${j}" aria-label="Zeit löschen">×</button></div>${mins(b)<mins(a)?"<small>Endet am Folgetag</small>":""}`).join("")}
       <div class="flex"><button id="mode">${manual?"Auswahl":"Minutengenau eingeben"}</button>${!manual&&pairs.length<12?'<button id="plus">+ Heizzeit</button>':''}</div>
       <small>Über Nacht z. B. 22:00–02:00. Leer bedeutet Absenkung, außer bei Übertrag vom Vortag.</small>
       ${work()?'<button id="close">Fertig</button>':`<p>Zeiten kopieren auf</p><div class="targets">${days.map((n,i)=>i===day?"":`<button data-to="${i}" aria-pressed="${targets.has(i)}" class="${targets.has(i)?"on":""}">${n.slice(0,2)}</button>`).join("")}</div>
       <div class="flex"><button id="copy" ${targets.size?"":"disabled"}>Kopieren</button><button id="close">Fertig</button></div>`}</section>`;
   }
   function plot(spans,i){
     const k=keys[i];
     return `       ${spans?`<span class="track">${spans[i].map(([a,b])=>`<i style="left:${a/14.4}%;width:${(b-a)/14.4}%"></i>`).join("")}</span>`:""}
       <small>${spans?spans[i].map(([a,b])=>clock(a)+"–"+clock(b)).join(" · ")||"Absenkung":esc(expanded(d)[k])||"Absenkung"}</small>`;
   }
   function render(){
     let spans,error="";
     try{spans=parse(d)}catch(e){error=e.message}
     if(!d.name.trim())error="Bitte den Plannamen eingeben.";
     else if(+d.comfort<+d.setback)error="Absenkung darf nicht höher als Komfort sein.";
     root.innerHTML=css+`<div class="flex"><button id="edit" class="${fresh()?"":"on"}">Bearbeiten</button><button id="new" class="${fresh()?"on":""}">Neu</button></div>
     <small>H05 · ${fresh()?"Neuer Plan bleibt inaktiv.":"Grundplan · Änderungen erst nach Bestätigung"}</small>
     <label>Planname<input data-field="name" maxlength="48" value="${esc(d.name)}"></label>
     <div class="flex">${temperature(d,"comfort","Komfort")}${temperature(d,"setback","Absenkung")}</div>
     <div class="flex"><button id="individual" class="${work()?"":"on"}">Einzeltage</button><button id="work" class="${work()?"on":""}">Arbeitswoche</button></div>
     ${work()?`<b>Arbeitstage auswählen</b>
     <div class="targets">${days.map((n,i)=>`<button data-work="${i}" aria-pressed="${d.rw_days.includes(String(i))}" class="${d.rw_days.includes(String(i))?"on":""}">${n.slice(0,2)}</button>`).join("")}</div>
     <small>Morgens zählt der aktuelle Tag. Abends zählt der nächste Tag.</small>
     ${profiles.map((p,i)=>`<button class="line" data-day="${i}" aria-expanded="${day===i}" style="grid-template-columns:1fr 1fr"><span>${labels[i]}</span><small>${esc(d[p])||"Keine Heizzeit"}</small></button>${day===i?detail():""}`).join("")}
     <p><b>Vorschau der Arbeitswoche</b></p>
     <button id="convert">Als Einzeltage übernehmen</button>`:""}
     <small>🟧 Komfort　🟦 Absenkung${work()?"":" · Tag antippen"}</small>
     <div class="line"><small>Uhrzeit</small><span class="scale"><span>00</span><span>06</span><span>12</span><span>18</span><span>24</span></span></div>
     ${keys.map((k,i)=>`<button class="line" ${work()?'disabled style="opacity:1"':`data-day="${i}" aria-expanded="${day===i}"`}><span>${days[i]}</span><span data-plot="${i}">
${plot(spans,i)}</span></button>${!work()&&day===i?detail():""}`).join("")}
     <small>Gespeichert wird die ausgewählte Planart. Die Vorschau zeigt die gültigen Zeiten.</small>
     <aside role="alert">${esc(error)}</aside>
     <div class="flex"><button id="undo">Abbrechen</button><button id="save" class="on" ${error?"disabled":""}>Zur Vorschau</button></div>
     <small>Abbrechen setzt den Entwurf zurück. Mit × oben schließen. Speichern erst in der Vorschau.</small>
     ${fresh()?"":'<button class="link" id="more">Weitere Optionen und Planverwaltung</button>'}
     <button class="link" id="plain">Standardformular</button>`;
   }
   root.addEventListener("keydown",e=>{if(e.key==="Enter"&&e.target.tagName==="INPUT"){e.preventDefault();e.stopPropagation();e.target.blur();render()}});
   root.addEventListener("input",e=>{
     const k=e.target.dataset.field;
     if(!k||e.target.tagName!=="INPUT")return;
     d[k]=e.target.value;dirty=true;sync();
     let message="",spans;
     try{spans=parse(d)}catch(err){message=err.message}
     if(k!=="name"){
       for(let i=0;i<7;i++){
         const line=root.querySelector(`[data-plot="${i}"]`);
         if(line)line.innerHTML=plot(spans,i);
       }
       if(work()){
         const label=root.querySelector(`[data-day="${profiles.indexOf(k)}"] small`);
         if(label)label.textContent=d[k]||"Keine Heizzeit";
       }
     }
     if(+d.comfort<+d.setback)message="Absenkung darf nicht höher als Komfort sein."
     if(!d.name.trim())message="Bitte den Plannamen eingeben.";
     root.querySelector("aside").textContent=message;
     root.querySelector("#save").disabled=!!message;
   });
   root.addEventListener("change",e=>{
     const el=e.target;
     if(el.tagName!=="SELECT")return;
     if(el.dataset.time){
       const [j,k]=el.dataset.time.split(","),pairs=rows(d[key()]);
       pairs[j][k]=el.value;d[key()]=pairs.map(p=>p.join("-")).join(", ");
     }else d[el.dataset.field]=el.value;
     dirty=true;sync();render();
   });
   root.addEventListener("click",async e=>{
     const b=e.target.closest("button");if(!b||!active()||form.disabled)return;
     e.stopPropagation();e.preventDefault();
     const {id,dataset:a}=b;
     if(id==="plain"){sync();dispose();return}
     if(id==="save"||id==="more"){
       render();if(root.querySelector("#save").disabled)return;
       d.rw_h03_next=id==="more"?"advanced":fresh()?"new":"review";
       sync();await step.updateComplete;
       if(!active())return;
       if(typeof step.submit!=="function"||Object.keys(d).some(k=>JSON.stringify(form.data?.[k]??(k==="rw_days"?[]:""))!==JSON.stringify(d[k]))){
         dispose();return;
       }
       await step.submit();return;
     }
     if(id==="undo"||id==="new"||id==="edit"){
       if(id!=="undo"&&fresh()===(id==="new"))return;
       if(dirty&&!confirm("Änderungen an diesem Entwurf verwerfen?"))return;
       d={...initial};
       if(id==="new"){d.rw_h03_next="new";d.name="";[...keys,...profiles].forEach(k=>d[k]="")}
       if((id==="edit"||id==="undo")&&returned){
         d.name=d.name||"Wochenplan";d.rw_h03_next="back";sync();
         await step.updateComplete;
         if(!active())return;
         if(typeof step.submit==="function"&&form.data?.rw_h03_next==="back")await step.submit();
         else dispose();
         return;
       }
       dirty=false;day=-1;targets.clear();literal=false;
     }else if(a.work!==undefined){
       const days=new Set(d.rw_days);
       if(days.has(a.work))days.delete(a.work);else days.add(a.work);
       d.rw_days=Array.from(days).sort();dirty=true;
     }else if(id==="work"||id==="individual"||id==="convert"){
       if(id==="convert"){
         try{parse(d)}catch(err){root.querySelector("aside").textContent=err.message;return}
         if(!confirm("Die sieben Einzelzeiten im Entwurf durch die Arbeitswoche ersetzen?"))return;
         d=expanded(d);
       }
       d.rw_mode=id==="work"?"work":"week";day=-1;literal=false;targets.clear();dirty=true;
     }else if(a.day!==undefined||id==="close"){
       day=id==="close"||day===+a.day?-1:+a.day;targets.clear();literal=false;
     }else if(id==="mode"){if(literal&&rows(d[key()]).some(p=>p.length!==2||p.some(x=>!/^\d\d:\d\d$/.test(x)))){root.querySelector("aside").textContent="Bitte zuerst die Eingabe prüfen.";return}literal=!literal;}
     else if(a.to!==undefined){const i=+a.to;if(i!==day){if(targets.has(i))targets.delete(i);else targets.add(i)}}
     else if(id==="copy"){
       if(!confirm("Eigene Zeiten ersetzen für "+[...targets].map(i=>days[i]).join(", ")+"?"))return;
       const next={...d};targets.forEach(i=>next[keys[i]]=d[key()]);
       try{parse(next)}catch(err){root.querySelector("aside").textContent=err.message;return}
       d=next;targets.clear();dirty=true;
     }else if(id==="plus"||a.del!==undefined){
       const pairs=rows(d[key()]);
       if(id==="plus"){
         const choices=[["06:00","08:00"],["15:00","20:00"],["11:00","13:00"],["20:00","22:00"]];
         const add=choices.find(pair=>{
           try{parse({...d,[key()]:[...pairs,pair].map(p=>p.join("-")).join(", ")});return true}catch{return false}
         });
         pairs.push(add||["15:00","20:00"]);
       }
       else{if(!confirm("Diese Heizzeit entfernen?"))return;pairs.splice(+a.del,1)}
       d[key()]=pairs.map(p=>p.join("-")).join(", ");dirty=true;
     }
     sync();render();
   });
   render();form.before(host);form.style.display="none";
   return {host,dispose,active,step,form,version:step.step};
 }
 const mounted=new Set(),fallback=new WeakMap();
 function scan(){
   if(document.hidden)return;
   for(const m of mounted){
     if(!m.active()||!m.host.isConnected||m.version!==m.step.step){
       if(!m.host.isConnected&&m.active())fallback.set(m.form,m.version);
       m.dispose();mounted.delete(m);
     }
   }
   if(mounted.size||!customElements.get("step-flow-form"))return;
   const roots=[document],seen=new Set(),dialogs=new Set();
   for(const r of roots){
     if(seen.has(r))continue;seen.add(r);
     for(const node of r.querySelectorAll(dialogs.has(r)?"*":"home-assistant,home-assistant-main,ha-dialog,ha-more-info-dialog,dialog-data-entry-flow,ha-config-flow,ha-options-flow,ha-dialog-data-entry-flow,step-flow-form,ha-dialog-manager,ha-dialog-box,ha-dialog-header,ha-form-dialog,ha-flow-form,ha-config-flow-dialog,ha-options-flow-dialog,dialog-config-flow,dialog-options-flow,ha-data-entry-flow,ha-flow,ha-config-flow-form,ha-dialog-surface")){
       if(node.localName==="step-flow-form"&&node.step?.step_id==="weekedit"){
         const form=node.shadowRoot?.querySelector("ha-form");
         if(!form||form.disabled||fallback.get(form)===node.step||[...mounted].some(m=>m.form===form))continue;
         const initial=data(form);if(!initial)continue;
         try{mounted.add(mount(form,node,initial))}catch(err){fallback.set(form,node.step);console.warn("Raumwärme H03",err)}
       }else if(node.shadowRoot){
         if(dialogs.has(r)||node.localName==="dialog-data-entry-flow")dialogs.add(node.shadowRoot);
         roots.push(node.shadowRoot);
       }
     }
   }
 }
 window.setInterval(scan,600);
})();
