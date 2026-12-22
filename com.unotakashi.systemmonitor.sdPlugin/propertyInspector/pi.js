// Property inspector of the System Monitor plugin (one page for every action).
// Every <select>/<input> with data-setting="name" (and data-default) is bound to the action's settings and saved at
// once with setSettings (the whole object); the plugin redraws the key or knob. Rows with data-for="cpu gpu ..."
// show only for those actions, data-platform="windows" only on that system, data-controller only on a key or knob.
// The lists come from the plugin:
//   sendToPlugin {"request": "describe"} -> sendToPropertyInspector {"describe": {"action", "platform", "metrics":
//     [{"id", "name", "levels": [high, critical] | null, "levelUnit": "%" | "% used" | "°C"}], "instanceLabel",
//     "sensorLevels": [high, critical]}}
//   and then {"instances": [{"id", "name", "kind"}], "error": null | "why"} (GPUs, drives, adapters or sensors)
// Warning levels are saved per metric: settings.levels[metric] = {"high": "85", "critical": "95"} ("" = default,
// "off" in the first box = no warnings).
"use strict";

let socket = null;
let piUUID = null;
let actionUUID = null;
let controller = null;
let settings = {};
let info = null; // the plugin's "describe" answer
let instances = null; // null until the plugin answered
let listError = null;

const DEFAULT_INSTANCE = { gpu: "First GPU", disk: "System drive", network: "All physical adapters" };

function kind() {
  return info ? info.action : (actionUUID || "").split(".").pop();
}

function option(select, value, text) {
  const o = document.createElement("option");
  o.value = value;
  o.textContent = text;
  select.appendChild(o);
}

// A select with fixed first options, the listed items, and the saved value kept when it is not listed.
function fillSelect(select, fixed, items, saved) {
  select.textContent = "";
  fixed.forEach(([value, text]) => option(select, value, text));
  (items || []).forEach((item) => option(select, item.id, item.name));
  const known = fixed.some(([v]) => v === saved) || (items || []).some((item) => item.id === saved);
  if (saved && !known) option(select, saved, items === null ? "Saved choice" : "Saved choice (not found)");
}

// The metric the warning levels apply to: one of the action's metrics, or for the sensors action the chosen
// temperature sensor ("sensor:<id>"; fans have no warnings).
function currentMetric() {
  if (!info) return null;
  const id = settings.metric || "";
  if (kind() === "sensors") {
    const sensors = instances || [];
    // "" = the first fan, else the first sensor (as the plugin chooses)
    const sensor = id ? sensors.find((s) => s.id === id) : sensors.find((s) => s.kind === "fan") || sensors[0];
    if (!sensor || sensor.kind !== "temperature") return null;
    return { id: "sensor:" + sensor.id, levels: info.sensorLevels || null, levelUnit: "\u00b0C" };
  }
  return info.metrics.find((m) => m.id === id) || info.metrics[0] || null;
}

function fill() {
  const k = kind();
  const metricSelect = document.getElementById("metric");
  const instanceSelect = document.getElementById("instance");
  if (k === "sensors") {
    document.getElementById("metric-label").textContent = "Sensor";
    fillSelect(metricSelect, [["", "First fan (or first sensor)"]], instances, settings.metric || "");
  } else {
    document.getElementById("metric-label").textContent = "Shows";
    fillSelect(metricSelect, [], info ? info.metrics : [], settings.metric || "");
  }
  if (info && info.instanceLabel) document.getElementById("instance-label").textContent = info.instanceLabel;
  if (k !== "sensors") {
    fillSelect(instanceSelect, [["", DEFAULT_INSTANCE[k] || "(default)"]], instances, settings.instance || "");
  }
  document.querySelectorAll("[data-setting]").forEach((el) => {
    const value = settings[el.dataset.setting];
    el.value = value === undefined || value === "" ? el.dataset.default : value;
    if (el.tagName === "SELECT" && el.selectedIndex < 0 && el.options.length) el.selectedIndex = 0;
  });
  document.querySelectorAll("[data-for]").forEach((el) => {
    el.hidden = !el.dataset.for.split(" ").includes(k);
  });
  document.querySelectorAll("[data-platform]").forEach((el) => {
    if (info && info.platform !== el.dataset.platform) el.hidden = true;
  });
  document.querySelectorAll("[data-controller]").forEach((el) => {
    el.hidden = controller !== null && el.dataset.controller !== controller;
  });
  const m = currentMetric();
  const row = document.getElementById("levels-row");
  row.hidden = !(m && m.levels);
  if (m && m.levels) {
    const saved = (settings.levels || {})[m.id] || {};
    const high = document.getElementById("level-high");
    const critical = document.getElementById("level-critical");
    high.placeholder = String(m.levels[0]);
    critical.placeholder = String(m.levels[1]);
    high.value = saved.high || "";
    critical.value = saved.critical || "";
    document.getElementById("level-unit").textContent = m.levelUnit || "";
  }
  const error = document.getElementById("error");
  error.hidden = !listError;
  error.textContent = listError || "";
}

function send(message) {
  if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
}

function saveSettings() {
  send({ event: "setSettings", context: piUUID, payload: settings });
}

function saveLevels() {
  const m = currentMetric();
  if (!m) return;
  const levels = Object.assign({}, settings.levels || {});
  const high = document.getElementById("level-high").value.trim();
  const critical = document.getElementById("level-critical").value.trim();
  if (high || critical) levels[m.id] = { high: high, critical: critical };
  else delete levels[m.id];
  settings.levels = levels;
  saveSettings();
}

function requestLists() {
  send({ event: "sendToPlugin", action: actionUUID, context: piUUID, payload: { request: "describe" } });
}

// Stream Dock calls this when the property inspector opens.
// eslint-disable-next-line no-unused-vars
function connectElgatoStreamDeckSocket(port, uuid, registerEvent, appInfo, actionInfo) {
  piUUID = uuid;
  try {
    const parsed = JSON.parse(actionInfo);
    actionUUID = parsed.action;
    controller = parsed.payload.controller || null;
    settings = parsed.payload.settings || {};
  } catch (e) {
    settings = {};
  }
  fill();
  socket = new WebSocket("ws://127.0.0.1:" + port);
  socket.onopen = () => {
    send({ event: registerEvent, uuid: uuid });
    send({ event: "getSettings", context: uuid });
    requestLists();
  };
  socket.onmessage = (message) => {
    const data = JSON.parse(message.data);
    const payload = data.payload || {};
    if (data.event === "didReceiveSettings") {
      settings = payload.settings || {};
      fill();
    } else if (data.event === "sendToPropertyInspector") {
      if (payload.describe) info = payload.describe;
      if (Array.isArray(payload.instances)) {
        instances = payload.instances;
        listError = payload.error || null;
      }
      fill();
    }
  };
}

document.addEventListener("change", (event) => {
  const el = event.target;
  if (el.id === "level-high" || el.id === "level-critical") {
    saveLevels();
    return;
  }
  if (el.dataset && el.dataset.setting) {
    settings[el.dataset.setting] = el.value;
    saveSettings();
    if (el.dataset.setting === "lhm" || el.dataset.setting === "lhmPort") requestLists();
    fill();
  }
});

document.addEventListener("click", (event) => {
  if (event.target.id === "rescan") requestLists();
});
