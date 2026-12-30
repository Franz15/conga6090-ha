import { MapCanvas } from "./map.js";

const $ = (id) => document.getElementById(id);

const STATE_LABELS = {
  docked: "En la base",
  cleaning: "Limpiando",
  mapping: "Mapeando",
  paused: "En pausa",
  returning: "Volviendo a la base",
  idle: "En espera",
  error: "Requiere atención",
  unknown: "Conectando...",
};

const CONSUMABLE_LABELS = {
  main_brush: "Cepillo central",
  side_brush: "Cepillo lateral",
  filter: "Filtro HEPA",
  dishcloth: "Mopa",
};

const DAY_KEYS = ["dom", "lun", "mar", "mie", "jue", "vie", "sab"];
const DAY_SHORT = { dom: "D", lun: "L", mar: "M", mie: "X", jue: "J", vie: "V", sab: "S" };
const FAN_BY_VAL = { 0: "Off", 1: "Eco", 2: "Normal", 3: "Turbo" };
const WATER_BY_VAL = { 0: "Off", 10: "Off", 11: "Bajo", 12: "Medio", 13: "Alto" };

let snapshot = null;
let currentMap = null;
let toastTimer = null;

function toast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 2800);
}

async function sendAction(action, payload = {}) {
  try {
    const res = await fetch("./api/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, ...payload }),
    });
    const data = await res.json();
    if (!res.ok || data.ok === false) {
      toast(data.error || data.result?.error || "No se pudo enviar la orden");
      return false;
    }
    return true;
  } catch {
    toast("Sin conexión con Home Assistant");
    return false;
  }
}

const mapView = new MapCanvas($("map-canvas"), {
  onSelectionChange() {
    updateMainButton();
  },
  onZoneDraftChange(pts) {
    setHint(pts ? "Pulsa 'Limpiar zona' abajo para empezar" : "Arrastra sobre el mapa para marcar la zona");
    updateMainButton();
  },
  async onAddVirtualZone(kind, pts) {
    const existing = (currentMap?.stored_zones || [])
      .filter((z) => z.points_m && z.points_m.length >= 2)
      .map((z) => ({
        points: z.points_m,
        type: z.type === 301 ? 301 : 200,
        name: z.name || "",
      }));
    existing.push({
      points: pts,
      type: kind === "nomop" ? 301 : 200,
      name: kind === "nomop" ? "Sin fregona" : "Prohibida",
    });
    if (await sendAction("set_virwall", { zones: existing })) {
      toast(kind === "nomop" ? "Zona sin fregona guardada" : "Zona prohibida guardada");
      setActiveTool(null);
    }
  },
  async onSplitRoom(roomId, start, end) {
    if (await sendAction("split_room", { room_id: roomId, start, end })) {
      toast("División enviada a la Conga");
      setActiveTool(null);
    }
  },
});

function setHint(text) {
  const el = $("hint-pill");
  if (!text) {
    el.classList.add("hidden");
  } else {
    el.textContent = text;
    el.classList.remove("hidden");
  }
}

function setActiveTool(tool) {
  mapView.setTool(tool);
  $("tool-zone").classList.toggle("active", tool === "zone");
  document.querySelectorAll("#edit-bar [data-tool]").forEach((b) => {
    b.classList.toggle("active", b.dataset.tool === tool);
  });
  const hints = {
    zone: "Arrastra un rectángulo sobre el mapa",
    nogo: "Dibuja la zona prohibida en el mapa",
    nomop: "Dibuja la zona sin fregona en el mapa",
    split: "Traza una línea sobre la habitación a dividir",
  };
  setHint(hints[tool] || "");
  updateMainButton();
}

function updateMainButton() {
  const btn = $("btn-main");
  const st = snapshot?.state?.state || "unknown";
  if (st === "cleaning" || st === "mapping") {
    btn.textContent = "Pausar";
    return;
  }
  if (st === "paused") {
    btn.textContent = "Reanudar";
    return;
  }
  if (mapView.tool === "zone" && mapView.getDraftZoneWorld()) {
    btn.textContent = "Limpiar zona";
    return;
  }
  const n = mapView.selectedRooms.length;
  btn.textContent = n > 0 ? `Limpiar ${n} ${n === 1 ? "habitación" : "habitaciones"}` : "Limpiar todo";
}

function renderState(snap) {
  snapshot = snap;
  const st = snap.state;
  const prefs = snap.prefs;

  const dot = $("status-dot");
  dot.className = "dot";
  if (!st.online) dot.classList.add("offline");
  else if (st.state === "error") dot.classList.add("error");
  else if (st.state === "cleaning" || st.state === "mapping") dot.classList.add("cleaning");
  else if (st.warning) dot.classList.add("warn");
  else dot.classList.add("online");

  $("status-label").textContent = st.online ? (STATE_LABELS[st.state] || st.state) : "Conga desconectada";

  const meta = [];
  if (st.battery != null) meta.push(`${st.battery}%${st.charging ? " cargando" : ""}`);
  if (st.current_room_name && st.state === "cleaning") meta.push(st.current_room_name);
  if (st.area != null && (st.state === "cleaning" || st.state === "paused")) meta.push(`${st.area} m²`);
  if (st.clean_time != null && (st.state === "cleaning" || st.state === "paused")) meta.push(`${st.clean_time} min`);
  $("status-meta").textContent = meta.join(" · ");

  const warn = $("banner-warning");
  if (st.warning) {
    warn.textContent = st.warning;
    warn.classList.remove("hidden");
  } else {
    warn.classList.add("hidden");
  }

  $("banner-pending-map").classList.toggle("hidden", !st.pending_map);

  document.querySelectorAll("#seg-fan button").forEach((b) => {
    b.classList.toggle("active", b.dataset.val === prefs.fan);
  });
  document.querySelectorAll("#seg-water button").forEach((b) => {
    b.classList.toggle("active", b.dataset.val === prefs.water);
  });
  $("chk-twice").checked = Boolean(prefs.twice);
  if (prefs.mode) $("sel-mode").value = prefs.mode;

  mapView.setPose(undefined, undefined, st.state === "cleaning" || st.state === "mapping");
  updateMainButton();
  renderOrders(snap.orders || []);
  renderConsumables(st.consumables_pct);
  renderHistory(snap.history || []);
  renderSettings(snap);
}

function renderMapPayload(payload) {
  currentMap = payload.map || null;
  mapView.setMap(currentMap, payload.pose, payload.trail);
  const empty = $("map-empty");
  if (!currentMap) {
    $("map-empty-text").textContent = payload.map_empty
      ? "La Conga no tiene ningún mapa guardado todavía."
      : "Esperando el mapa de la Conga 6090...";
    empty.classList.remove("hidden");
  } else {
    empty.classList.add("hidden");
  }
  renderSavedMaps();
}

function fmtMinutes(totalMin) {
  const h = Math.floor(totalMin / 60) % 24;
  const m = totalMin % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

function maskToDays(mask) {
  return DAY_KEYS.filter((_, i) => (mask & (1 << i)) !== 0);
}

function renderOrders(orders) {
  const box = $("orders-list");
  box.replaceChildren();
  if (!orders.length) {
    const p = document.createElement("div");
    p.className = "empty-note";
    p.textContent = "No hay horarios guardados en la Conga.";
    box.appendChild(p);
    return;
  }

  for (const o of orders) {
    const card = document.createElement("div");
    card.className = "card";

    const top = document.createElement("div");
    top.className = "row-between";

    const left = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = `${fmtMinutes(o.day_time || 0)} · ${o.order_name || "Horario"}`;
    const sub = document.createElement("div");
    sub.className = "meta";
    const days = maskToDays(o.weekday || 0).map((d) => DAY_SHORT[d]).join(" ") || "Una vez";
    const rooms = (o.roomPer || []).map((r) => r.room_name || `#${r.room_id}`).filter(Boolean);
    sub.textContent = `${days}${rooms.length ? " · " + rooms.join(", ") : " · Toda la casa"}`;
    left.append(title, sub);

    const toggle = document.createElement("input");
    toggle.type = "checkbox";
    toggle.checked = Boolean(o.enable);
    toggle.addEventListener("change", () => saveExistingOrderToggle(o, toggle.checked));

    top.append(left, toggle);

    const actions = document.createElement("div");
    actions.className = "btn-row";
    const btnEdit = document.createElement("button");
    btnEdit.className = "btn sm";
    btnEdit.textContent = "Editar";
    btnEdit.addEventListener("click", () => openOrderDialog(o));

    const btnDel = document.createElement("button");
    btnDel.className = "btn sm danger";
    btnDel.textContent = "Borrar";
    btnDel.addEventListener("click", async () => {
      if (confirm("¿Borrar este horario de la Conga?")) {
        if (await sendAction("delete_order", { orderid: o.orderid })) toast("Horario borrado");
      }
    });

    actions.append(btnEdit, btnDel);
    card.append(top, actions);
    box.appendChild(card);
  }
}

async function saveExistingOrderToggle(o, enable) {
  const rooms = (o.roomPer || []).map((r) => ({
    room: r.room_id,
    fan: FAN_BY_VAL[r.windpower] || "Normal",
    water: WATER_BY_VAL[r.waterlevel] || "Off",
    mop: "Off",
    twice: Boolean(r.twiceclean),
  }));
  const plan = {
    orderid: o.orderid,
    name: o.order_name || "Horario",
    time: fmtMinutes(o.day_time || 0),
    days: maskToDays(o.weekday || 0),
    enable,
    rooms,
  };
  await sendAction("save_order", { order: plan });
}

function renderConsumables(cons) {
  const box = $("consumables-list");
  box.replaceChildren();
  if (!cons) {
    const p = document.createElement("div");
    p.className = "empty-note";
    p.textContent = "Esperando datos de consumibles de la Conga...";
    box.appendChild(p);
    return;
  }
  for (const [key, label] of Object.entries(CONSUMABLE_LABELS)) {
    const info = cons[key];
    if (!info) continue;
    const card = document.createElement("div");
    card.className = "card";

    const row = document.createElement("div");
    row.className = "row-between";
    const name = document.createElement("strong");
    name.textContent = label;
    const pct = document.createElement("span");
    pct.className = "meta";
    pct.textContent = `${info.pct}% (${info.used_h}/${info.life_h} h)`;
    row.append(name, pct);

    const bar = document.createElement("div");
    bar.className = `bar${info.pct <= 15 ? " low" : ""}`;
    const fill = document.createElement("span");
    fill.style.width = `${info.pct}%`;
    bar.appendChild(fill);

    const btn = document.createElement("button");
    btn.className = "btn sm ghost";
    btn.textContent = "Reiniciar contador";
    btn.addEventListener("click", async () => {
      if (confirm(`¿Reiniciar contador de ${label}?`)) {
        if (await sendAction("reset_consumable", { which: key })) toast(`${label} reiniciado`);
      }
    });

    card.append(row, bar, btn);
    box.appendChild(card);
  }
}

function renderHistory(items) {
  const box = $("history-list");
  box.replaceChildren();
  if (!items.length) {
    const p = document.createElement("div");
    p.className = "empty-note";
    p.textContent = "Todavía no hay limpiezas registradas.";
    box.appendChild(p);
    return;
  }
  const fmt = new Intl.DateTimeFormat("es-ES", { dateStyle: "medium", timeStyle: "short" });
  for (const h of items) {
    const card = document.createElement("div");
    card.className = "card";
    const row = document.createElement("div");
    row.className = "row-between";
    const when = document.createElement("strong");
    when.textContent = fmt.format(new Date((h.ts || 0) * 1000));
    const stats = document.createElement("span");
    stats.className = "meta";
    stats.textContent = `${h.area_m2 ?? 0} m² · ${h.duration_min ?? 0} min`;
    row.append(when, stats);
    card.appendChild(row);
    box.appendChild(card);
  }
}

function renderSavedMaps() {
  const box = $("maps-list");
  box.replaceChildren();
  const maps = currentMap?.house?.maps || [];
  if (!maps.length) {
    const p = document.createElement("div");
    p.className = "meta";
    p.textContent = currentMap ? `Mapa activo: ${currentMap.name}` : "Sin mapas listados aún.";
    box.appendChild(p);
    return;
  }
  for (const m of maps) {
    const row = document.createElement("div");
    row.className = "row-between";
    const name = document.createElement("span");
    name.textContent = m.name || `Mapa ${m.id}`;
    const btns = document.createElement("div");
    btns.className = "btn-row";
    const bUse = document.createElement("button");
    bUse.className = "btn sm";
    bUse.textContent = "Activar";
    bUse.addEventListener("click", () => sendAction("select_map", { map_id: m.id }));
    const bDel = document.createElement("button");
    bDel.className = "btn sm danger";
    bDel.textContent = "Borrar";
    bDel.addEventListener("click", () => {
      if (confirm(`¿Borrar el mapa "${name.textContent}"?`)) sendAction("delete_map", { map_id: m.id });
    });
    btns.append(bUse, bDel);
    row.append(name, btns);
    box.appendChild(row);
  }
}

function renderSettings(snap) {
  const q = snap.state.quiet;
  if (q && document.activeElement !== $("quiet-start") && document.activeElement !== $("quiet-end")) {
    $("quiet-open").checked = Boolean(q.is_open);
    $("quiet-start").value = fmtMinutes(q.begin_time ?? 1320);
    $("quiet-end").value = fmtMinutes(q.end_time ?? 420);
  }
  const v = snap.state.voice;
  if (v && document.activeElement !== $("voice-vol")) {
    $("voice-on").checked = Boolean(v.voiceMode);
    $("voice-vol").value = String(v.volume ?? 8);
    $("voice-vol-val").textContent = String(v.volume ?? 8);
  }
  const dl = $("device-info");
  dl.replaceChildren();
  const rows = [
    ["Modelo", snap.identity.model],
    ["Identificador", snap.identity.project_type || "-"],
    ["Número de serie", snap.identity.sn || "Pendiente de arranque"],
    ["Conexión", snap.state.online ? "Local (sin nube)" : "Desconectada"],
    ["Actualizaciones OTA", "Bloqueadas (seguro)"],
  ];
  for (const [k, val] of rows) {
    const dt = document.createElement("dt");
    dt.textContent = k;
    const dd = document.createElement("dd");
    dd.textContent = val;
    dl.append(dt, dd);
  }
}

function openOrderDialog(existing = null) {
  const dlg = $("dlg-order");
  $("dlg-order-title").textContent = existing ? "Editar horario" : "Nuevo horario";
  $("ord-id").value = existing?.orderid ? String(existing.orderid) : "";
  $("ord-name").value = existing?.order_name || "Limpieza";
  $("ord-time").value = existing ? fmtMinutes(existing.day_time || 0) : "10:00";

  const activeDays = new Set(existing ? maskToDays(existing.weekday || 0) : ["lun", "mar", "mie", "jue", "vie"]);
  document.querySelectorAll("#ord-days button").forEach((b) => {
    b.classList.toggle("active", activeDays.has(b.dataset.day));
  });

  const firstRoom = (existing?.roomPer || [])[0];
  $("ord-fan").value = firstRoom ? (FAN_BY_VAL[firstRoom.windpower] || "Normal") : (snapshot?.prefs?.fan || "Normal");
  $("ord-water").value = firstRoom ? (WATER_BY_VAL[firstRoom.waterlevel] || "Off") : (snapshot?.prefs?.water || "Off");
  $("ord-twice").checked = Boolean(firstRoom?.twiceclean);

  const selectedRoomIds = new Set((existing?.roomPer || []).map((r) => Number(r.room_id)));
  const box = $("ord-rooms");
  box.replaceChildren();
  for (const r of mapView.namedRooms()) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `chip${selectedRoomIds.has(r.id) ? " active" : ""}`;
    b.dataset.rid = String(r.id);
    b.textContent = r.name;
    b.addEventListener("click", () => b.classList.toggle("active"));
    box.appendChild(b);
  }
  dlg.showModal();
}

function openRenameDialog() {
  const rooms = mapView.namedRooms();
  if (!rooms.length) {
    toast("No hay habitaciones cargadas todavía");
    return;
  }
  const box = $("rename-rows");
  box.replaceChildren();
  for (const r of rooms) {
    const row = document.createElement("div");
    row.className = "rename-item";
    row.dataset.rid = String(r.id);

    const inp = document.createElement("input");
    inp.type = "text";
    inp.maxLength = 24;
    inp.value = r.name;

    const sel = document.createElement("select");
    for (const [val, label] of [[1, "Suave"], [2, "Azulejos"], [3, "Madera"], [4, "Alfombra"]]) {
      const opt = document.createElement("option");
      opt.value = String(val);
      opt.textContent = label;
      if ((r.material || 1) === val) opt.selected = true;
      sel.appendChild(opt);
    }
    row.append(inp, sel);
    box.appendChild(row);
  }
  $("dlg-rooms").showModal();
}

function bindUI() {
  document.querySelectorAll(".tab").forEach((t) => {
    t.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
      document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
      t.classList.add("active");
      $(`view-${t.dataset.tab}`).classList.add("active");
      if (t.dataset.tab === "map") mapView.render();
    });
  });

  $("btn-main").addEventListener("click", async () => {
    const st = snapshot?.state?.state;
    if (st === "cleaning" || st === "mapping") {
      await sendAction("pause");
      return;
    }
    if (st === "paused") {
      await sendAction("resume");
      return;
    }
    if (mapView.tool === "zone") {
      const pts = mapView.getDraftZoneWorld();
      if (pts) {
        if (await sendAction("clean_zone", { points: pts })) {
          setActiveTool(null);
          toast("Limpiando zona");
        }
        return;
      }
    }
    if (mapView.selectedRooms.length > 0) {
      if (await sendAction("clean_rooms", { room_ids: mapView.selectedRooms })) {
        toast("Limpiando habitaciones seleccionadas");
      }
      return;
    }
    await sendAction("start");
  });

  $("btn-home").addEventListener("click", () => sendAction("home"));
  $("btn-locate").addEventListener("click", () => sendAction("locate"));

  $("seg-fan").addEventListener("click", (e) => {
    const val = e.target.closest("button")?.dataset.val;
    if (val) sendAction("set_fan", { level: val });
  });
  $("seg-water").addEventListener("click", (e) => {
    const val = e.target.closest("button")?.dataset.val;
    if (val) sendAction("set_water", { level: val });
  });
  $("chk-twice").addEventListener("change", (e) => sendAction("set_twice", { on: e.target.checked }));
  $("sel-mode").addEventListener("change", (e) => sendAction("set_mode", { mode: e.target.value }));

  $("tool-fit").addEventListener("click", () => mapView.fit());
  $("tool-zone").addEventListener("click", () => {
    $("edit-bar").classList.add("hidden");
    $("tool-edit").classList.remove("active");
    setActiveTool(mapView.tool === "zone" ? null : "zone");
  });
  $("tool-edit").addEventListener("click", () => {
    const open = $("edit-bar").classList.toggle("hidden");
    $("tool-edit").classList.toggle("active", !open);
    if (open) setActiveTool(null);
  });
  $("btn-close-edit").addEventListener("click", () => {
    $("edit-bar").classList.add("hidden");
    $("tool-edit").classList.remove("active");
    setActiveTool(null);
  });
  document.querySelectorAll("#edit-bar [data-tool]").forEach((b) => {
    b.addEventListener("click", () => setActiveTool(mapView.tool === b.dataset.tool ? null : b.dataset.tool));
  });
  $("btn-merge-rooms").addEventListener("click", async () => {
    if (mapView.selectedRooms.length < 2) {
      toast("Toca al menos 2 habitaciones en el mapa para unirlas");
      return;
    }
    if (await sendAction("merge_rooms", { room_ids: mapView.selectedRooms })) {
      mapView.clearSelection();
      toast("Unión enviada a la Conga");
    }
  });
  $("btn-rename-rooms").addEventListener("click", openRenameDialog);
  $("btn-clear-zones").addEventListener("click", async () => {
    if (confirm("¿Borrar todas las zonas prohibidas y sin fregona del mapa?")) {
      if (await sendAction("set_virwall", { zones: [] })) toast("Zonas borradas");
    }
  });

  $("btn-save-map").addEventListener("click", () => sendAction("save_map", { save: true }));
  $("btn-discard-map").addEventListener("click", () => sendAction("save_map", { save: false }));
  $("btn-refresh-map").addEventListener("click", () => sendAction("refresh_map"));
  $("btn-new-map").addEventListener("click", () => {
    if (confirm("¿Empezar un mapeo nuevo de la casa?")) sendAction("start_new_map");
  });
  $("btn-reload-all").addEventListener("click", async () => {
    await sendAction("refresh_map");
    await sendAction("refresh_orders");
    toast("Solicitud enviada a la Conga");
  });

  $("btn-new-order").addEventListener("click", () => openOrderDialog(null));
  $("btn-ord-cancel").addEventListener("click", () => $("dlg-order").close());
  document.querySelectorAll("#ord-days button").forEach((b) => {
    b.addEventListener("click", () => b.classList.toggle("active"));
  });

  $("form-order").addEventListener("submit", async (e) => {
    e.preventDefault();
    const days = [...document.querySelectorAll("#ord-days button.active")].map((b) => b.dataset.day);
    if (!days.length) {
      toast("Elige al menos un día");
      return;
    }
    const chosenRooms = [...document.querySelectorAll("#ord-rooms .chip.active")].map((b) => Number(b.dataset.rid));
    const roomIds = chosenRooms.length ? chosenRooms : mapView.namedRooms().map((r) => r.id);
    const fan = $("ord-fan").value;
    const water = $("ord-water").value;
    const twice = $("ord-twice").checked;

    const plan = {
      name: $("ord-name").value.trim() || "Limpieza",
      time: $("ord-time").value || "10:00",
      days,
      enable: true,
      rooms: roomIds.map((id) => ({ room: id, fan, water, mop: "Off", twice })),
    };
    const oid = $("ord-id").value;
    if (oid) plan.orderid = Number(oid);

    if (await sendAction("save_order", { order: plan })) {
      $("dlg-order").close();
      toast("Horario guardado en la Conga");
    }
  });

  $("btn-rooms-cancel").addEventListener("click", () => $("dlg-rooms").close());
  $("form-rooms").addEventListener("submit", async (e) => {
    e.preventDefault();
    const rooms = [...document.querySelectorAll("#rename-rows .rename-item")].map((row) => ({
      room_id: Number(row.dataset.rid),
      room_name: row.querySelector("input").value.trim(),
      material: Number(row.querySelector("select").value),
    }));
    if (await sendAction("rename_rooms", { rooms, map_name: currentMap?.name || "Interior" })) {
      $("dlg-rooms").close();
      toast("Habitaciones actualizadas");
    }
  });

  $("btn-save-quiet").addEventListener("click", async () => {
    const parseMin = (v) => {
      const [h, m] = (v || "00:00").split(":").map(Number);
      return (h || 0) * 60 + (m || 0);
    };
    if (await sendAction("set_quiet", {
      is_open: $("quiet-open").checked,
      begin_time: parseMin($("quiet-start").value),
      end_time: parseMin($("quiet-end").value),
    })) toast("No molestar guardado");
  });

  $("voice-vol").addEventListener("input", (e) => {
    $("voice-vol-val").textContent = e.target.value;
  });
  $("btn-save-voice").addEventListener("click", async () => {
    if (await sendAction("set_voice", {
      voice_on: $("voice-on").checked,
      volume: Number($("voice-vol").value),
    })) toast("Voz actualizada");
  });
}

function connectSSE() {
  const es = new EventSource("./api/events");
  es.addEventListener("state", (e) => renderState(JSON.parse(e.data)));
  es.addEventListener("map", (e) => renderMapPayload(JSON.parse(e.data)));
  es.addEventListener("pose", (e) => {
    const p = JSON.parse(e.data);
    mapView.setPose(p.robot, p.trail);
  });
  es.addEventListener("orders", (e) => {
    if (snapshot) snapshot.orders = JSON.parse(e.data);
    renderOrders(JSON.parse(e.data));
  });
  es.addEventListener("history", (e) => {
    if (snapshot) snapshot.history = JSON.parse(e.data);
    renderHistory(JSON.parse(e.data));
  });
}

bindUI();
connectSSE();
