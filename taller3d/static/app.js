"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let AJUSTES = {};
let FILAMENTOS = [];

// ------------------------------------------------------------------ utilidades
async function api(ruta, opciones = {}) {
  const init = { ...opciones };
  if (init.body && !(init.body instanceof FormData)) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(init.body);
  }
  const r = await fetch(ruta, init);
  const datos = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(datos.detail || `Error ${r.status}`);
  return datos;
}

function toast(msg, tipo = "") {
  const el = document.createElement("div");
  el.className = `toast ${tipo}`;
  el.textContent = msg;
  $("#toast").append(el);
  setTimeout(() => el.remove(), tipo === "mal" ? 9000 : 4500);
}

function dinero(n) {
  const moneda = AJUSTES.moneda || "ARS";
  try {
    return new Intl.NumberFormat("es-AR", { style: "currency", currency: moneda,
      maximumFractionDigits: n >= 1000 ? 0 : 2 }).format(n);
  } catch { return `${moneda} ${Number(n).toFixed(2)}`; }
}
const gramos = (g) => `${Number(g).toLocaleString("es-AR", { maximumFractionDigits: 1 })} g`;
function duracion(seg) {
  if (seg == null) return "—";
  seg = Math.round(seg);
  const h = Math.floor(seg / 3600), m = Math.floor((seg % 3600) / 60);
  return h ? `${h} h ${m} min` : `${m} min`;
}
const temp = (par) => par && par[0] != null
  ? `${Math.round(par[0])}°${par[1] ? ` / ${Math.round(par[1])}°` : ""}` : "—";

// ------------------------------------------------------------------ navegación
function irA(tab) {
  $$(".nav button[data-tab]").forEach((b) => b.classList.toggle("activo", b.dataset.tab === tab));
  $$(".tab").forEach((s) => s.classList.toggle("activo", s.id === `tab-${tab}`));
  try { localStorage.setItem("tab", tab); } catch {}
  if (tab === "historial") cargarHistorial();
  if (tab === "inventario") cargarFilamentos();
}
$$(".nav button[data-tab]").forEach((b) => b.addEventListener("click", () => irA(b.dataset.tab)));

// ------------------------------------------------------------------ impresora
async function actualizarEstado() {
  const con = $("#conexion");
  try {
    const e = await api("/api/estado");
    if (!e.conectada) {
      con.className = "conexion mal";
      con.lastElementChild.textContent = "Impresora desconectada";
      $("#estado-chip").textContent = "Sin conexión";
      $("#estado-chip").className = "chip mal";
      return;
    }
    con.className = "conexion ok";
    con.lastElementChild.textContent = "Impresora conectada";
    const chip = $("#estado-chip");
    chip.textContent = e.estado;
    chip.className = "chip " + (e.codigo === 14 ? "mal" : e.codigo === 9 ? "ok" : e.libre ? "" : "imprimiendo");
    $("#estado-archivo").textContent = e.libre ? "" : (e.archivo || "");
    const prog = e.libre && e.codigo !== 9 ? 0 : e.progreso;
    $("#progreso-barra").style.width = `${prog}%`;
    $("#v-progreso").textContent = e.libre ? "—" : `${e.progreso}%`;
    $("#v-capa").textContent = !e.libre && e.capas ? `${e.capa} / ${e.capas}` : "—";
    $("#v-restante").textContent = !e.libre && e.restante_s ? duracion(e.restante_s) : "—";
    $("#v-velocidad").textContent = !e.libre && e.velocidad_mm_s ? `${e.velocidad_mm_s} mm/s` : "—";
    $("#t-boquilla").textContent = temp(e.boquilla);
    $("#t-cama").textContent = temp(e.cama);
    $("#t-camara").textContent = temp(e.camara);
    $("#cama-secado").textContent = e.secado
      ? `Manteniendo ${Math.round(e.secado.cama)}° hasta las ${new Date(e.secado.hasta).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`
      : "La app mantiene la temperatura y apaga la cama al terminar. Se cancela sola si arranca una impresión.";
    actualizarGrabacion(!e.libre);
  } catch {
    con.className = "conexion mal";
    con.lastElementChild.textContent = "App sin respuesta";
  }
}

let ultimaConsultaGrab = 0;
async function actualizarGrabacion(ocupada) {
  const el = $("#grabando");
  if (!ocupada) { el.hidden = true; return; }
  if (Date.now() - ultimaConsultaGrab < 9000) return;
  ultimaConsultaGrab = Date.now();
  try {
    const { grabacion: g } = await api("/api/timelapse");
    el.hidden = !g.grabando;
    if (g.grabando) el.lastElementChild.textContent = `Timelapse · ${g.fotos} foto${g.fotos === 1 ? "" : "s"}`;
  } catch { el.hidden = true; }
}

async function actualizarCanvas() {
  try {
    const c = await api("/api/canvas");
    $("#canvas").innerHTML = c.bandejas.map((b) => `
      <div class="bandeja ${b.cargada ? "" : "vacia"}">
        <span class="swatch" style="background:${esc(b.color || "#333")}"></span>
        <div><b>${b.id + 1}</b></div>
        <div class="muted">${b.cargada ? esc(b.tipo || b.nombre || "Cargada") : "Vacía"}</div>
      </div>`).join("");
  } catch (e) {
    $("#canvas").innerHTML = `<span class="muted">${esc(e.message)}</span>`;
  }
}

// Cámara: MJPEG en vivo; si falla, fotos cada 3 s.
const camara = $("#camara");
let modoFoto = null;
camara.addEventListener("error", () => {
  if (modoFoto) return;
  $(".camara").classList.add("sin-video");
  modoFoto = setInterval(() => {
    const img = new Image();
    img.onload = () => { camara.src = img.src; $(".camara").classList.remove("sin-video"); };
    img.src = `/api/foto?t=${Date.now()}`;
  }, 3000);
});
camara.addEventListener("load", () => $(".camara").classList.remove("sin-video"));

$$("[data-accion]").forEach((b) => b.addEventListener("click", async () => {
  const a = b.dataset.accion;
  if (a === "detener" && !confirm("¿Detener la impresión? No se puede reanudar.")) return;
  b.disabled = true;
  try { await api(`/api/impresora/${a}`, { method: "POST" }); toast("Comando enviado", "ok"); }
  catch (e) { toast(e.message, "mal"); }
  finally { b.disabled = false; setTimeout(actualizarEstado, 1000); }
}));

$("#cama-aplicar").addEventListener("click", async (ev) => {
  const cama = Number($("#cama-temp").value), horas = Number($("#cama-horas").value);
  if (!(cama >= 0 && cama <= 100)) return toast("La cama va de 0 a 100 °C", "mal");
  ev.target.disabled = true;
  try {
    await api("/api/temperatura", { method: "POST", body: { cama, horas: horas > 0 ? horas : null } });
    toast(`Cama a ${cama}°${horas > 0 ? ` durante ${horas} h` : ""}`, "ok");
  } catch (e) { toast(e.message, "mal"); }
  finally { ev.target.disabled = false; setTimeout(actualizarEstado, 1000); }
});
$("#cama-apagar").addEventListener("click", async () => {
  try { await api("/api/temperatura", { method: "DELETE" }); toast("Cama apagada", "ok"); }
  catch (e) { toast(e.message, "mal"); }
  finally { setTimeout(actualizarEstado, 1000); }
});

// ------------------------------------------------------------------ inventario
function opcionesFilamento(seleccionado, conVacio = false) {
  const ops = FILAMENTOS.map((f) =>
    `<option value="${f.id}" ${f.id === seleccionado ? "selected" : ""}>` +
    `${esc(f.material)} · ${esc(f.color_nombre || "sin color")}${f.marca ? " · " + esc(f.marca) : ""} ` +
    `(${Math.round(f.peso_restante_g)} g)</option>`).join("");
  return (conVacio ? `<option value="">Sin asignar</option>` : "") + ops;
}

async function cargarFilamentos() {
  FILAMENTOS = await api("/api/filamentos");
  const sel = $("#sel-filamento");
  const previo = Number(sel.value) || null;
  sel.innerHTML = FILAMENTOS.length ? opcionesFilamento(previo) : `<option value="">PLA genérico (cargá tu inventario)</option>`;

  const total = FILAMENTOS.reduce((s, f) => s + f.peso_restante_g, 0);
  $("#inv-resumen").textContent = FILAMENTOS.length
    ? `${FILAMENTOS.length} rollo(s) · ${gramos(total)} disponibles` : "";
  $("#lista-filamentos").innerHTML = FILAMENTOS.length ? FILAMENTOS.map((f) => {
    const pct = Math.max(0, Math.min(100, f.peso_restante_g / (f.peso_inicial_g || 1) * 100));
    const nivel = pct < 10 ? "critico" : pct < 25 ? "bajo" : "";
    return `<div class="card rollo">
      <div class="rollo-cab">
        <span class="swatch" style="background:${esc(f.color_hex)}"></span>
        <div><b>${esc(f.material)} · ${esc(f.color_nombre || "Sin color")}</b>
          <span class="muted">${esc(f.marca || "Sin marca")}${f.bandeja != null ? ` · Canvas ${f.bandeja + 1}` : ""}</span></div>
      </div>
      <div class="barra ${nivel}"><div style="width:${pct}%"></div></div>
      <div class="rollo-pie">
        <span>${gramos(f.peso_restante_g)} de ${gramos(f.peso_inicial_g)} · ${dinero(f.precio_kg)}/kg</span>
        <span class="btns">
          <button class="btn sutil" data-editar="${f.id}">Editar</button>
          <button class="btn sutil peligro" data-borrar="${f.id}">Quitar</button>
        </span>
      </div>
    </div>`;
  }).join("") : `<div class="card vacio">Todavía no cargaste filamentos.<br>Agregá tus rollos con su precio por kg para que los presupuestos sean reales.</div>`;
}

const dlg = $("#dlg-filamento");
let editando = null;
function abrirFilamento(f = null) {
  editando = f ? f.id : null;
  $("#dlg-fil-titulo").textContent = f ? "Editar rollo" : "Agregar rollo";
  const form = $("#form-filamento");
  form.reset();
  const datos = f || { material: "PLA", peso_inicial_g: 1000, peso_restante_g: 1000, densidad: 1.24,
    precio_kg: 0, color_hex: "#cccccc", perfil_slicer: "Elegoo PLA @ECC2" };
  for (const [k, v] of Object.entries(datos)) {
    if (form.elements[k]) form.elements[k].value = v ?? "";
  }
  dlg.showModal();
}
$("#btn-nuevo-fil").addEventListener("click", () => abrirFilamento());
$("#lista-filamentos").addEventListener("click", async (ev) => {
  const ed = ev.target.closest("[data-editar]"), bo = ev.target.closest("[data-borrar]");
  if (ed) abrirFilamento(FILAMENTOS.find((f) => f.id === Number(ed.dataset.editar)));
  if (bo && confirm("¿Quitar este rollo del inventario?")) {
    await api(`/api/filamentos/${bo.dataset.borrar}`, { method: "DELETE" });
    cargarFilamentos();
  }
});
// Al cambiar el material, sugerir perfil y densidad.
const DENSIDADES = { PLA: 1.24, PETG: 1.27, ABS: 1.04, ASA: 1.07, TPU: 1.21, PC: 1.2 };
$("#form-filamento").elements.material.addEventListener("change", (ev) => {
  const form = ev.target.form, mat = ev.target.value.trim();
  const base = Object.keys(DENSIDADES).find((k) => mat.toUpperCase().startsWith(k));
  if (base) form.elements.densidad.value = DENSIDADES[base];
  const perfil = [...form.elements.perfil_slicer.options].map((o) => o.value)
    .find((p) => p.toLowerCase() === `elegoo ${mat.toLowerCase()} @ecc2`);
  if (perfil) form.elements.perfil_slicer.value = perfil;
});
dlg.addEventListener("close", async () => {
  if (dlg.returnValue !== "guardar") return;
  const fd = new FormData($("#form-filamento"));
  const datos = Object.fromEntries(fd.entries());
  for (const k of ["peso_inicial_g", "peso_restante_g", "precio_kg", "densidad"]) datos[k] = Number(datos[k]);
  datos.bandeja = datos.bandeja === "" ? null : Number(datos.bandeja);
  try {
    if (editando) await api(`/api/filamentos/${editando}`, { method: "PUT", body: datos });
    else await api("/api/filamentos", { method: "POST", body: datos });
    toast("Inventario actualizado", "ok");
    cargarFilamentos();
  } catch (e) { toast(e.message, "mal"); }
});

// ------------------------------------------------------------------ presupuesto
const inputArchivo = $("#archivo"), drop = $("#drop");
inputArchivo.addEventListener("change", () => {
  const f = inputArchivo.files[0];
  $("#drop-texto").textContent = f ? `${f.name} · ${(f.size / 1048576).toFixed(1)} MB` : "Arrastrá un archivo o hacé clic para elegirlo";
  drop.classList.toggle("con-archivo", !!f);
});
["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("sobre"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, () => drop.classList.remove("sobre")));
drop.addEventListener("drop", (e) => {
  e.preventDefault();
  if (e.dataTransfer.files.length) { inputArchivo.files = e.dataTransfer.files; inputArchivo.dispatchEvent(new Event("change")); }
});

$("#form-presupuesto").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const form = ev.target, btn = $("#btn-calcular");
  const fd = new FormData();
  fd.append("archivo", inputArchivo.files[0]);
  if (form.filamento_id.value) fd.append("filamento_id", form.filamento_id.value);
  fd.append("capa", form.capa.value);
  fd.append("relleno", form.relleno.value);
  fd.append("cantidad", form.cantidad.value);
  fd.append("soportes", form.soportes.checked);
  fd.append("brim", form.brim.checked);
  fd.append("orientar", form.orientar.checked);
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span>Laminando…`;
  try {
    const t = await api("/api/presupuestos", { method: "POST", body: fd });
    mostrarTrabajo(t);
  } catch (e) { toast(e.message, "mal"); }
  finally { btn.disabled = false; btn.textContent = "Calcular presupuesto"; }
});

function mostrarTrabajo(t) {
  const p = t.presupuesto, a = t.analisis;
  const multiple = a.filamentos.length > 1;
  const faltan = p.materiales.filter((m) => m.alcanza === false);
  const avisos = [
    ...(p.sin_precio.length ? [`Sin precio por kg: ${p.sin_precio.join(", ")}. Cargalo en Inventario para un costo real.`] : []),
    ...faltan.map((m) => `No alcanza ${m.filamento}: quedan ${gramos(m.restante_g)} y se necesitan ${gramos(m.gramos * p.cantidad)}.`),
  ];
  $("#resultado").innerHTML = `
  <div class="res-grid">
    <div class="card">
      <h2>${esc(t.nombre)}</h2>
      ${avisos.map((x) => `<div class="aviso">${esc(x)}</div>`).join("")}
      <div class="metricas">
        <div class="metrica"><span>Tiempo por pieza</span><b>${duracion(a.tiempo_s)}</b></div>
        <div class="metrica"><span>Filamento por pieza</span><b>${gramos(p.gramos_por_pieza)}</b></div>
        <div class="metrica"><span>Capas</span><b>${a.capas ?? "—"}</b></div>
        <div class="metrica"><span>Cambios de color</span><b>${a.cambios_color}</b></div>
      </div>
      <h3>Material</h3>
      <table>
        <tr><th>${multiple ? "Slot" : ""}</th><th>Filamento</th><th class="num">Modelo</th><th class="num">Purga</th><th class="num">Costo</th></tr>
        ${p.materiales.map((m) => `<tr>
          <td>${multiple ? `T${m.indice + 1}` : ""} <span class="swatch" style="background:${esc(m.color_hex)}"></span></td>
          <td>${FILAMENTOS.length ? `<select data-slot="${m.indice}">${opcionesFilamento(m.filamento_id, true)}</select>` : esc(m.filamento)}</td>
          <td class="num">${gramos(m.gramos_modelo)}</td>
          <td class="num">${gramos(m.gramos_purga)}</td>
          <td class="num">${dinero(m.costo)}</td></tr>`).join("")}
      </table>
      <p class="muted pequeno">Capa ${a.altura_capa ?? "—"} mm · relleno ${esc(a.relleno || "—")} · ${a.soportes ? "con" : "sin"} soportes.
        La purga incluye la carga inicial y los cambios de color del Canvas (M6211), más ${AJUSTES.purga_extra_g} g de purga extra configurada.</p>
    </div>
    <div class="card precio-card">
      <h3>Precio sugerido</h3>
      <div class="precio-final">${dinero(p.precio)}</div>
      <div class="muted">${p.cantidad > 1 ? `${p.cantidad} piezas · ${dinero(p.precio_unitario)} c/u · ` : ""}ganancia ${dinero(p.ganancia)} (${p.margen_pct}%)</div>
      <div style="margin-top:14px">
        ${p.lineas.filter((l) => l.monto).map((l) => `<div class="linea"><span>${esc(l.concepto)}</span><span>${dinero(l.monto)}</span></div>`).join("")}
        <div class="linea total"><span>Costo total</span><span>${dinero(p.costo_total)}</span></div>
      </div>
      <label style="display:block;margin-top:10px">Cantidad
        <input type="number" min="1" value="${p.cantidad}" id="res-cantidad"></label>
      <div class="botones">
        <button class="btn primario grande" id="btn-imprimir" ${t.estado === "enviado" ? "disabled" : ""}>
          ${t.estado === "enviado" ? "Ya enviado" : "Enviar a imprimir"}</button>
        <a class="btn" href="/api/trabajos/${t.id}/gcode">Descargar G-code</a>
      </div>
    </div>
  </div>`;

  $$("#resultado select[data-slot]").forEach((s) => s.addEventListener("change", async () => {
    const asignacion = { [s.dataset.slot]: s.value ? Number(s.value) : null };
    mostrarTrabajo(await api(`/api/trabajos/${t.id}`, { method: "PUT", body: { asignacion } }));
  }));
  $("#res-cantidad").addEventListener("change", async (e) => {
    mostrarTrabajo(await api(`/api/trabajos/${t.id}`, { method: "PUT", body: { cantidad: Number(e.target.value) || 1 } }));
  });
  $("#btn-imprimir").addEventListener("click", () => enviar(t));
}

async function enviar(t) {
  const p = t.presupuesto;
  const lista = p.materiales.map((m) => `  • ${m.filamento}: ${gramos(m.gramos)}`).join("\n");
  if (!confirm(`¿Enviar "${t.nombre}" a la impresora y empezar a imprimir?\n\n` +
    `Tiempo: ${duracion(t.analisis.tiempo_s)}\n${lista}\n\n` +
    `Antes de enviar: la cama limpia y sin objetos, y el filamento cargado hasta la boquilla ` +
    `(probá extruir desde la pantalla de la impresora y verificá que salga plástico).` +
    (p.cantidad > 1 ? `\n\nSe imprime 1 pieza (repetí el envío para las demás).` : ""))) return;
  const btn = $("#btn-imprimir");
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span>Enviando…`;
  try {
    await api(`/api/trabajos/${t.id}/imprimir`, { method: "POST", body: { descontar_inventario: true, iniciar: true } });
    toast("¡Impresión iniciada! El consumo se descontó del inventario.", "ok");
    cargarFilamentos();
    irA("impresora");
  } catch (e) {
    toast(e.message, "mal");
    btn.disabled = false;
    btn.textContent = "Enviar a imprimir";
  }
}

// ------------------------------------------------------------------ historial
const fechaHora = (seg) => seg ? new Date(seg * 1000).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" }) : "—";
const CHIP_RESULTADO = { 1: "ok", 2: "", 3: "mal", 0: "imprimiendo" };
let IMPRESIONES = [];

async function cargarImpresiones() {
  const tabla = $("#tabla-impresiones");
  try {
    IMPRESIONES = await api("/api/historial_impresora");
  } catch (e) {
    tabla.innerHTML = `<tr><td class="vacio">${esc(e.message)}</td></tr>`;
    return;
  }
  if (!IMPRESIONES.length) { tabla.innerHTML = `<tr><td class="vacio">La impresora todavía no registra impresiones.</td></tr>`; return; }
  tabla.innerHTML = `<tr><th>Inicio</th><th>Archivo</th><th>Resultado</th><th class="num">Duración</th><th>Filamento</th><th class="num">Timelapse</th></tr>` +
    IMPRESIONES.map((i, n) => `<tr>
      <td>${fechaHora(i.inicio)}</td>
      <td>${esc(i.archivo.replace(/\.gcode$/i, ""))}</td>
      <td><span class="chip ${CHIP_RESULTADO[i.estado] ?? ""}">${esc(i.resultado)}</span></td>
      <td class="num">${duracion(i.duracion_s)}</td>
      <td>${celdaConsumo(i, n)}</td>
      <td class="num">${i.timelapse ? `<button class="btn sutil" data-video="${esc(i.timelapse)}">Ver video</button>` : `<span class="muted">—</span>`}</td>
    </tr>`).join("");
}
function celdaConsumo(i, n) {
  const partes = (i.consumo || []).map((c) => c.descontado
    ? `${gramos(c.gramos)} <span class="muted">· ${esc(c.rollo || "rollo")}</span>`
    : `${gramos(c.gramos)} <span class="muted">· sin descontar</span>`);
  let txt = partes.join("<br>");
  if (!partes.length) txt = i.gramos_sugeridos ? `<span class="muted">≈ ${gramos(i.gramos_sugeridos)} · sin registrar</span>` : `<span class="muted">—</span>`;
  if (i.pendiente) txt += ` <button class="btn sutil" data-descontar="${n}">Descontar</button>`;
  return txt;
}

$("#tabla-impresiones").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-video]");
  if (b) abrirVideo(b.dataset.video);
  const d = ev.target.closest("[data-descontar]");
  if (d) abrirDescontar(IMPRESIONES[Number(d.dataset.descontar)]);
});

const dlgDesc = $("#dlg-descontar");
let impDescontar = null;
async function abrirDescontar(imp) {
  impDescontar = imp;
  const rollos = await api("/api/filamentos");
  const sel = $("#desc-rollo");
  sel.innerHTML = rollos.map((r) => `<option value="${r.id}">${esc(`${r.marca} ${r.color_nombre}`.trim())} — ${gramos(r.peso_restante_g)} restantes</option>`).join("");
  if (!rollos.length) { toast("No hay rollos en el inventario", "mal"); return; }
  $("#form-descontar").elements.gramos.value = imp.gramos_sugeridos ?? "";
  $("#desc-info").textContent = `${imp.archivo.replace(/\.gcode$/i, "")} · ${fechaHora(imp.inicio)} · ${imp.resultado}`;
  dlgDesc.showModal();
}
dlgDesc.addEventListener("close", async () => {
  if (dlgDesc.returnValue !== "descontar" || !impDescontar) return;
  const f = $("#form-descontar").elements;
  try {
    await api(`/api/consumos/${encodeURIComponent(impDescontar.id)}/descontar`, { method: "POST",
      body: { filamento_id: Number(f.filamento_id.value), gramos: Number(f.gramos.value),
              archivo: impDescontar.archivo, resultado: impDescontar.resultado.toLowerCase() } });
    toast(`Descontados ${gramos(f.gramos.value)}`, "ok");
    cargarImpresiones();
  } catch (e) { toast(e.message, "mal"); }
});

const dlgVideo = $("#dlg-video");
let videoActual = null;
async function abrirVideo(sid) {
  videoActual = sid;
  const { videos } = await api("/api/timelapse");
  const v = videos.find((x) => x.id === sid) || {};
  const imp = IMPRESIONES.find((i) => i.timelapse === sid);
  $("#video-titulo").textContent = (v.archivo || sid).replace(/\.gcode$/i, "");
  $("#video-info").textContent = `${v.fotos ?? "?"} fotos · ${v.duracion_video_s ?? "?"} s de video · ${v.mb ?? "?"} MB` +
    (imp ? ` · impresión de ${duracion(imp.duracion_s)}` : "");
  $("#video").src = `/api/timelapse/${encodeURIComponent(sid)}.mp4`;
  $("#video-descargar").href = $("#video").src;
  dlgVideo.showModal();
}
dlgVideo.addEventListener("close", () => { $("#video").pause(); $("#video").removeAttribute("src"); $("#video").load(); });
$("#video-borrar").addEventListener("click", async () => {
  if (!videoActual || !confirm("¿Borrar este timelapse? No se puede recuperar.")) return;
  try { await api(`/api/timelapse/${encodeURIComponent(videoActual)}`, { method: "DELETE" }); toast("Timelapse borrado", "ok"); }
  catch (e) { toast(e.message, "mal"); }
  dlgVideo.close();
  cargarImpresiones();
});

async function cargarHistorial() {
  cargarImpresiones();
  const trabajos = await api("/api/trabajos");
  const tabla = $("#tabla-historial");
  if (!trabajos.length) { tabla.innerHTML = `<tr><td class="vacio">Sin trabajos todavía.</td></tr>`; return; }
  tabla.innerHTML = `<tr><th>Fecha</th><th>Modelo</th><th>Estado</th><th class="num">Tiempo</th>
    <th class="num">Filamento</th><th class="num">Precio</th><th></th></tr>` +
    trabajos.map((t) => `<tr>
      <td>${new Date(t.creado).toLocaleString("es-AR", { dateStyle: "short", timeStyle: "short" })}</td>
      <td>${esc(t.nombre)}${t.cantidad > 1 ? ` ×${t.cantidad}` : ""}</td>
      <td><span class="chip ${t.estado === "enviado" ? "ok" : ""}">${t.estado === "enviado" ? "Impreso" : t.estado === "subido" ? "Subido" : "Presupuesto"}</span></td>
      <td class="num">${duracion(t.analisis.tiempo_s)}</td>
      <td class="num">${gramos(t.presupuesto.gramos_por_pieza)}</td>
      <td class="num">${dinero(t.precio)}</td>
      <td class="num"><button class="btn sutil" data-abrir="${t.id}">Abrir</button>
        <button class="btn sutil peligro" data-quitar="${t.id}">Borrar</button></td></tr>`).join("");
}
$("#tabla-historial").addEventListener("click", async (ev) => {
  const ab = ev.target.closest("[data-abrir]"), qu = ev.target.closest("[data-quitar]");
  if (ab) {
    const t = await api(`/api/trabajos/${ab.dataset.abrir}/recalcular`, { method: "POST" });
    irA("presupuesto");
    mostrarTrabajo(t);
  }
  if (qu && confirm("¿Borrar este registro?")) {
    await api(`/api/trabajos/${qu.dataset.quitar}`, { method: "DELETE" });
    cargarHistorial();
  }
});

// ------------------------------------------------------------------ ajustes
const CAMPOS_AJUSTES = [
  ["moneda", "Moneda", "Código ISO: ARS, USD…", "text"],
  ["precio_kwh", "Precio del kWh", "Mirá tu factura de luz"],
  ["consumo_w", "Consumo de la impresora (W)", "Promedio imprimiendo; ~150 W en PLA"],
  ["precio_impresora", "Precio de la impresora", "Lo que pagaste, para amortizarla"],
  ["vida_util_h", "Vida útil (horas)", "En cuántas horas querés recuperar la inversión"],
  ["mantenimiento_h", "Mantenimiento por hora", "Boquillas, PEI, correas, lubricante"],
  ["mano_obra_h", "Tu hora de trabajo", "Para preparar, retirar y limpiar"],
  ["minutos_preparacion", "Minutos de preparación por pedido", "Se cobra una vez por pedido"],
  ["purga_extra_g", "Purga extra por impresión (g)", "Línea de purga/skirt no medidos"],
  ["factor_falla_pct", "Margen por fallas (%)", "Colchón por impresiones que salen mal"],
  ["margen_pct", "Ganancia (%)", "Sobre el costo total"],
  ["extras_fijos", "Extras fijos por pedido", "Embalaje, envío, etc."],
  ["redondeo", "Redondear precio a múltiplos de", "0 para no redondear"],
  ["densidad_default", "Densidad por defecto (g/cm³)", "Si el slot no tiene filamento asignado"],
];
async function cargarAjustes() {
  AJUSTES = await api("/api/ajustes");
  $("#form-ajustes").innerHTML = CAMPOS_AJUSTES.map(([k, l, ayuda, tipo]) => `
    <label>${l}<input name="${k}" type="${tipo || "number"}" step="any" value="${esc(AJUSTES[k])}"><small>${ayuda}</small></label>`).join("") +
    `<button class="btn primario">Guardar configuración</button>`;
}
$("#form-ajustes").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const datos = Object.fromEntries(new FormData(ev.target).entries());
  try { AJUSTES = await api("/api/ajustes", { method: "PUT", body: datos }); toast("Configuración guardada", "ok"); }
  catch (e) { toast(e.message, "mal"); }
});

// ------------------------------------------------------------------ inicio
(async function inicio() {
  const perfiles = await api("/api/perfiles").catch(() => []);
  $("#sel-perfil").innerHTML = perfiles.map((p) => `<option>${esc(p)}</option>`).join("");
  await Promise.all([cargarAjustes(), cargarFilamentos()]);
  let tab = "impresora";
  try { tab = localStorage.getItem("tab") || tab; } catch {}
  const hash = location.hash.slice(1);
  const trabajoId = hash.match(/^trabajo-(\d+)$/);
  if (trabajoId) {
    irA("presupuesto");
    api(`/api/trabajos/${trabajoId[1]}/recalcular`, { method: "POST" }).then(mostrarTrabajo).catch(() => {});
  } else {
    irA($(`#tab-${hash}`) ? hash : tab);
  }
  actualizarEstado();
  actualizarCanvas();
  setInterval(actualizarEstado, 3000);
  setInterval(actualizarCanvas, 30000);
})();
