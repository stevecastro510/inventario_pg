'use strict';
/* Servicio técnico — PWA. Habla solo con /api/v1. Los cambios de texto, equipos, inicio y salida
   se guardan primero en el teléfono (cola) y se envían cuando hay señal. */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const clonar = o => JSON.parse(JSON.stringify(o));

const ETQ = {
  estado: { abierto: 'Abierto', asignado: 'Asignado', en_atencion: 'En atención', terminado: 'Terminado', firmado: 'Firmado', anulado: 'Anulado' },
  tipo: { servicio: 'Servicio', alquiler: 'Alquiler', contrato: 'Contrato', garantia: 'Garantía', demo: 'Demo', prestamo: 'Préstamo' },
  acto: { recepcion: 'Recepción', entrega: 'Entrega' },
  lugar: { local_ms: 'Local MS', on_site: 'On-Site' },
  campo: { atencion: 'Atención', referencia_ot: 'Ref./O.T.', tipo_atencion: 'Tipo de atención', acto: 'Acto', lugar: 'Lugar', fecha: 'Fecha',
    accesorios: 'Accesorios', falla_reportada: 'Falla reportada', descripcion_trabajo: 'Descripción del trabajo',
    observaciones: 'Observaciones', cliente: 'Cliente', cliente_id: 'Cliente', equipos: 'Equipos' },
  rol: { jefe: 'Jefe de servicio', tecnico: 'Técnico', administracion: 'Administración' },
};

/* ------------------------------------------------------------------ almacenamiento local */
const store = {
  get(k, d = null) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* sin espacio */ } },
  del(k) { try { localStorage.removeItem(k); } catch { /* nada */ } },
};
let sesion = store.get('sesion');
const rol = () => sesion?.usuario?.rol;
const esJefe = () => rol() === 'jefe';
const esGestion = () => rol() === 'jefe' || rol() === 'administracion';

/* ------------------------------------------------------------------ red */
async function api(metodo, ruta, cuerpo) {
  let r;
  try {
    r = await fetch('/api/v1' + ruta, {
      method: metodo,
      headers: { 'Content-Type': 'application/json', ...(sesion ? { Authorization: 'Bearer ' + sesion.token } : {}) },
      body: cuerpo ? JSON.stringify(cuerpo) : undefined,
    });
  } catch {
    const e = new Error('Sin conexión'); e.red = true; throw e;
  }
  let datos = null;
  try { datos = await r.json(); } catch { /* sin cuerpo */ }
  if (r.status === 401 && sesion && ruta !== '/login') {
    cerrarSesionLocal();
    throw new Error('Tu sesión venció. Inicia sesión otra vez.');
  }
  if (!r.ok) { const e = new Error(datos?.error || 'Error ' + r.status); e.status = r.status; throw e; }
  return datos;
}

function cerrarSesionLocal() {
  sesion = null; store.del('sesion');
  location.hash = '#/login';
}

let avisoTimer;
function avisar(texto, tipo = '') {
  const el = $('#aviso');
  el.textContent = texto; el.className = 'aviso ' + tipo; el.hidden = false;
  clearTimeout(avisoTimer); avisoTimer = setTimeout(() => { el.hidden = true; }, tipo === 'error' ? 6000 : 3000);
}

/* ------------------------------------------------------------------ cola de cambios (sin conexión) */
const cola = () => store.get('outbox', []);
let sincronizando = false;

function actualizarBanner() {
  const b = $('#banner'), n = cola().length, conflictos = store.get('conflictos', []).length;
  const partes = [];
  if (!navigator.onLine) partes.push('Sin conexión');
  if (n) partes.push(`${n} cambio${n > 1 ? 's' : ''} por enviar`);
  if (conflictos) partes.push(`${conflictos} para revisar`);
  b.hidden = partes.length === 0;
  b.className = 'banner' + (partes.length && navigator.onLine && !n && conflictos === 0 ? ' ok' : '');
  b.textContent = partes.join(' · ');
}

function encolar(item) {
  const q = cola();
  q.push({ ...item, id: Date.now() + Math.random() });
  store.set('outbox', q);
  actualizarBanner();
  sincronizar();
}

function camposPendientes(casoId) {
  const s = new Set();
  for (const it of cola()) if (it.tipo === 'patch' && it.caso_id === casoId) Object.keys(it.cuerpo.cambios).forEach(c => s.add(c));
  return s;
}

async function sincronizar() {
  if (sincronizando || !sesion) return;
  sincronizando = true;
  try {
    let q = cola();
    while (q.length) {
      const it = q[0];
      try {
        const r = await api(it.metodo, it.ruta, it.cuerpo);
        q = cola().filter(x => x.id !== it.id); store.set('outbox', q);
        if (r?.caso) {
          if (r.conflictos && Object.keys(r.conflictos).length) registrarConflictos(it, r.conflictos);
          aplicarRespuesta(r.caso);
        } else if (r?.id) aplicarRespuesta(r);
      } catch (e) {
        if (e.red) break;
        q = cola().filter(x => x.id !== it.id); store.set('outbox', q);   // el servidor lo rechazó: no se reintenta
        avisar('No se pudo guardar un cambio: ' + e.message, 'error');
      }
      q = cola();
    }
  } finally {
    sincronizando = false;
    actualizarBanner();
  }
}

function registrarConflictos(item, conflictos) {
  const lista = store.get('conflictos', []);
  for (const [campo, v] of Object.entries(conflictos)) {
    const mio = item.cuerpo.cambios[campo].nuevo;
    const i = lista.findIndex(c => c.caso_id === item.caso_id && c.campo === campo);
    const reg = { caso_id: item.caso_id, campo, mio, actual: v.actual };
    if (i >= 0) lista[i] = reg; else lista.push(reg);
  }
  store.set('conflictos', lista);
}
const conflictosDe = id => store.get('conflictos', []).filter(c => c.caso_id === id);

window.addEventListener('online', () => { actualizarBanner(); sincronizar(); });
window.addEventListener('offline', actualizarBanner);
setInterval(sincronizar, 15000);

/* ------------------------------------------------------------------ caché de casos para consultar sin señal */
function guardarCache(caso) {
  store.set('caso_' + caso.id, caso);
  const ids = store.get('cache_ids', []).filter(i => i !== caso.id);
  ids.unshift(caso.id);
  for (const viejo of ids.splice(25)) store.del('caso_' + viejo);
  store.set('cache_ids', ids);
}

/* ------------------------------------------------------------------ estructura general */
const vista = () => $('#vista');
function barra(titulo, { atras = null } = {}) {
  const b = $('#barra');
  if (!sesion) { b.hidden = true; return; }
  b.hidden = false;
  const enlaces = [['#/', 'Casos']];
  if (esGestion()) enlaces.push(['#/clientes', 'Clientes']);
  if (esJefe()) enlaces.push(['#/personal', 'Personal']);
  b.innerHTML = (atras ? `<a href="${atras}" aria-label="Volver">←</a>` : '') +
    `<span class="titulo">${esc(titulo)}</span>` +
    (atras ? '' : enlaces.map(([h, t]) => `<a href="${h}" class="${location.hash === h || (h === '#/' && !location.hash) ? 'activo' : ''}">${t}</a>`).join('')) +
    `<button id="salir" type="button">Salir</button>`;
  $('#salir').onclick = async () => {
    if (cola().length && !confirm('Tienes cambios sin enviar. Si sales, se perderán. ¿Salir de todos modos?')) return;
    try { await api('POST', '/logout'); } catch { /* sin señal: se cierra igual en este teléfono */ }
    store.del('outbox'); store.del('conflictos'); cerrarSesionLocal();
  };
}
const chipEstado = e => `<span class="chip e-${e}">${ETQ.estado[e] || e}</span>`;
const hora = iso => iso ? new Date(iso).toLocaleTimeString('es-PE', { hour: '2-digit', minute: '2-digit' }) : '';
const fechaCorta = iso => iso ? iso.slice(8, 10) + '/' + iso.slice(5, 7) + '/' + iso.slice(0, 4) : '';
const fechaHora = iso => iso ? new Date(iso).toLocaleString('es-PE', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

/* ------------------------------------------------------------------ rutas */
const RUTAS = [
  [/^#\/login$/, vistaLogin], [/^#?\/?$/, vistaLista], [/^#\/caso\/(\d+)$/, vistaCaso], [/^#\/nuevo$/, vistaNuevo],
  [/^#\/clientes$/, vistaClientes], [/^#\/cliente\/(nuevo|\d+)$/, vistaCliente], [/^#\/personal$/, vistaPersonal],
  [/^#\/historial\/(\d+)$/, vistaHistorial],
];
let versionVista = 0;
async function enrutar() {
  const h = location.hash || '#/';
  if (!sesion && h !== '#/login') { location.hash = '#/login'; return; }
  if (sesion && h === '#/login') { location.hash = '#/'; return; }
  ctx.casoId = null;
  const mia = ++versionVista;
  for (const [re, fn] of RUTAS) {
    const m = h.match(re);
    if (m) {
      try { await fn(...m.slice(1)); } catch (e) { if (mia === versionVista) vista().innerHTML = `<div class="tarjeta vacio">${esc(e.message)}</div>`; }
      return;
    }
  }
  vista().innerHTML = '<div class="tarjeta vacio">Página no encontrada.</div>';
}
window.addEventListener('hashchange', enrutar);

/* ------------------------------------------------------------------ acceso */
function vistaLogin() {
  barra('');
  vista().innerHTML = `
    <form class="login tarjeta" id="f-login" autocomplete="on">
      <img src="/static/logo.png" alt="Multimedia Solutions">
      <h1 style="text-align:center">Servicio técnico</h1>
      <div class="campo"><label for="u">Usuario</label><input id="u" type="text" autocomplete="username" autocapitalize="none" required></div>
      <div class="campo"><label for="c">Contraseña</label><input id="c" type="password" autocomplete="current-password" required></div>
      <button class="btn ancho" type="submit">Entrar</button>
      <p class="peq tenue" id="msg-login" role="alert"></p>
    </form>`;
  $('#f-login').onsubmit = async ev => {
    ev.preventDefault();
    $('#msg-login').textContent = '';
    try {
      const r = await api('POST', '/login', { usuario: $('#u').value, clave: $('#c').value, dispositivo: navigator.userAgent.slice(0, 100) });
      sesion = { token: r.token, usuario: r.usuario }; store.set('sesion', sesion);
      location.hash = '#/';
    } catch (e) { $('#msg-login').textContent = e.red ? 'No hay conexión con el servidor.' : e.message; }
  };
}

/* ------------------------------------------------------------------ lista de casos */
const listaEstado = { filtro: 'activos', q: '', mios: false, pagina: 1 };
const GRUPOS = { activos: 'abierto,asignado,en_atencion,terminado', todos: '', terminados: 'terminado,firmado', anulados: 'anulado' };

async function vistaLista() {
  barra('Casos');
  vista().innerHTML = `
    <div class="filtros">
      <input id="q" type="search" placeholder="Buscar cliente, serie, OT…" value="${esc(listaEstado.q)}" aria-label="Buscar">
      <select id="grupo" aria-label="Estado" style="max-width:9rem">
        ${Object.keys(GRUPOS).map(g => `<option value="${g}" ${g === listaEstado.filtro ? 'selected' : ''}>${g[0].toUpperCase() + g.slice(1)}</option>`).join('')}
      </select>
    </div>
    ${esJefe() ? `<label class="check"><input type="checkbox" id="mios" ${listaEstado.mios ? 'checked' : ''}> Solo los que tengo asignados</label>` : ''}
    ${esJefe() ? '<a class="btn ancho" href="#/nuevo" style="margin-bottom:.8rem">+ Nuevo caso</a>' : ''}
    <div id="casos"></div>`;
  const recargar = () => { listaEstado.pagina = 1; cargarCasos(); };
  $('#q').oninput = debounce(e => { listaEstado.q = e.target.value; recargar(); }, 300);
  $('#grupo').onchange = e => { listaEstado.filtro = e.target.value; recargar(); };
  if ($('#mios')) $('#mios').onchange = e => { listaEstado.mios = e.target.checked; recargar(); };
  await cargarCasos();
}

async function cargarCasos() {
  const cont = $('#casos');
  if (!cont) return;
  const p = new URLSearchParams({ estado: GRUPOS[listaEstado.filtro], q: listaEstado.q, pagina: listaEstado.pagina });
  if (listaEstado.mios) p.set('mios', '1');
  let datos, sinRed = false;
  try { datos = await api('GET', '/casos?' + p); store.set('lista', datos.casos); }
  catch (e) {
    if (!e.red) { cont.innerHTML = `<div class="tarjeta vacio">${esc(e.message)}</div>`; return; }
    sinRed = true;
    datos = { casos: (store.get('lista', []) || []), total: 0, pagina: 1, por_pagina: 30 };
  }
  const html = datos.casos.map(c => `
    <a class="caso" href="#/caso/${c.id}">
      <div class="fila1"><span class="cliente">${esc(c.cliente)}</span>${chipEstado(c.estado)}</div>
      <div class="peq tenue">N° ${c.numero_interno} · ${ETQ.tipo[c.tipo_atencion] || ''} · ${fechaCorta(c.fecha)}${c.referencia_ot ? ' · OT ' + esc(c.referencia_ot) : ''}</div>
      ${c.equipos ? `<div class="peq">${esc(c.equipos)}</div>` : ''}
      <div class="peq tenue">${c.tecnicos.length ? '👤 ' + c.tecnicos.map(esc).join(', ') : 'Sin técnico asignado'}</div>
    </a>`).join('');
  cont.innerHTML = (sinRed ? '<p class="tenue peq">Sin conexión: se muestra la última lista guardada.</p>' : '') +
    (html || '<div class="tarjeta vacio">No hay casos con estos filtros.</div>') +
    (!sinRed && datos.pagina * datos.por_pagina < datos.total ? '<button class="btn sec ancho" id="mas" type="button">Cargar más</button>' : '');
  if ($('#mas')) $('#mas').onclick = async () => {
    listaEstado.pagina++;
    p.set('pagina', listaEstado.pagina);
    const mas = await api('GET', '/casos?' + p);
    $('#mas').remove();
    cont.insertAdjacentHTML('beforeend', mas.casos.map(c => `<a class="caso" href="#/caso/${c.id}"><div class="fila1"><span class="cliente">${esc(c.cliente)}</span>${chipEstado(c.estado)}</div><div class="peq tenue">N° ${c.numero_interno} · ${fechaCorta(c.fecha)}</div></a>`).join(''));
  };
}

/* ------------------------------------------------------------------ detalle y edición de un caso */
const ctx = { casoId: null, caso: null, firma: '', repintar: false };

const firmaDe = c => JSON.stringify([c.estado, c.permisos.acciones, c.permisos.editar, c.tecnicos, c.cliente, c.anulado_motivo, conflictosDe(c.id).length]);

function aplicarRespuesta(caso) {
  guardarCache(caso);
  if (ctx.casoId !== caso.id || !ctx.caso) return;
  const locales = ctx.caso.campos, pend = camposPendientes(caso.id), confl = conflictosDe(caso.id);
  ctx.caso = { ...caso, base: clonar(caso.campos), campos: clonar(caso.campos) };
  for (const c of pend) ctx.caso.campos[c] = locales[c];
  for (const k of confl) ctx.caso.campos[k.campo] = k.mio;
  const f = firmaDe(ctx.caso);
  if (f !== ctx.firma) {
    if (document.activeElement && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) && vista().contains(document.activeElement)) ctx.repintar = true;
    else pintarCaso();
  }
}

async function vistaCaso(id) {
  ctx.casoId = +id; ctx.caso = null; ctx.firma = '';
  barra('Caso', { atras: '#/' });
  vista().innerHTML = '<div class="vacio">Cargando…</div>';
  await cargarCaso();
}

async function cargarCaso() {
  let caso;
  try { caso = await api('GET', '/casos/' + ctx.casoId); guardarCache(caso); }
  catch (e) {
    if (!e.red) throw e;
    caso = store.get('caso_' + ctx.casoId);
    if (!caso) throw new Error('Sin conexión y este caso no está guardado en el teléfono.');
  }
  const locales = ctx.caso?.campos, pend = camposPendientes(ctx.casoId);
  ctx.caso = { ...caso, base: clonar(caso.campos), campos: clonar(caso.campos) };
  if (locales) for (const c of pend) ctx.caso.campos[c] = locales[c];
  for (const k of conflictosDe(ctx.casoId)) ctx.caso.campos[k.campo] = k.mio;
  pintarCaso();
}

function opciones(mapa, actual, vacio) {
  return (vacio ? `<option value="">${vacio}</option>` : '') + Object.entries(mapa).map(([k, t]) => `<option value="${k}" ${k === actual ? 'selected' : ''}>${t}</option>`).join('');
}

function filaEquipo(e = {}, off) {
  return `<div class="equipo">
    <input type="text" data-eq="marca" placeholder="Marca" value="${esc(e.marca)}" ${off} aria-label="Marca">
    <input type="text" data-eq="modelo" placeholder="Modelo" value="${esc(e.modelo)}" ${off} aria-label="Modelo">
    <input type="text" data-eq="serie" placeholder="N° de serie" value="${esc(e.serie)}" ${off} aria-label="Serie">
    ${off ? '' : '<button type="button" class="btn peligro mini" data-quitar aria-label="Quitar equipo">✕</button>'}
  </div>`;
}

function pintarCaso() {
  const c = ctx.caso; if (!c) return;
  ctx.firma = firmaDe(c); ctx.repintar = false;
  const f = c.campos, p = c.permisos, off = p.editar ? '' : 'disabled';
  barra('Caso N° ' + c.numero_interno, { atras: '#/' });
  const confl = conflictosDe(c.id);
  const activos = c.tecnicos.filter(t => !t.retirado);
  const miId = sesion.usuario.id;
  vista().innerHTML = `
    <div class="tarjeta">
      <div class="fila" style="justify-content:space-between;align-items:center">
        <div><h1>${esc(c.cliente.razon_social)}</h1>
          <div class="peq tenue">${c.cliente.ruc ? 'RUC ' + esc(c.cliente.ruc) + ' · ' : ''}${esc(c.cliente.telefono || '')}</div>
          <div class="peq tenue">${esc(c.cliente.direccion || '')}</div></div>
        <div style="flex:0 0 auto">${chipEstado(c.estado)}</div>
      </div>
      ${c.estado === 'anulado' ? `<p class="peq" style="color:var(--rojo)"><b>Anulado:</b> ${esc(c.anulado_motivo || '')}</p>` : ''}
      ${esJefe() && p.editar ? '<button class="btn sec mini" id="cambiar-cliente" type="button" style="margin-top:.5rem">Cambiar cliente</button><div id="buscar-cliente"></div>' : ''}
    </div>

    ${confl.map(k => `<div class="conflicto" data-conflicto="${k.campo}">
      <b>Otra persona cambió «${ETQ.campo[k.campo] || k.campo}» mientras tú lo editabas.</b>
      <div class="peq">Lo de ellos:</div><blockquote>${esc(typeof k.actual === 'string' ? k.actual : JSON.stringify(k.actual))}</blockquote>
      <div class="peq">Lo tuyo:</div><blockquote>${esc(typeof k.mio === 'string' ? k.mio : JSON.stringify(k.mio))}</blockquote>
      <div class="fila"><button class="btn mini" data-resolver="mio" type="button">Usar el mío</button>
      <button class="btn sec mini" data-resolver="ellos" type="button">Usar el de ellos</button></div></div>`).join('')}

    <div class="tarjeta">
      <h2>Datos de la atención</h2>
      <div class="fila">
        <div class="campo"><label for="f-atencion">Atención</label><input id="f-atencion" data-campo="atencion" type="text" value="${esc(f.atencion)}" ${off}></div>
        <div class="campo"><label for="f-ot">Ref./O.T. N°</label><input id="f-ot" data-campo="referencia_ot" type="text" value="${esc(f.referencia_ot)}" ${off}></div>
      </div>
      <div class="fila">
        <div class="campo"><label for="f-tipo">Tipo de atención</label><select id="f-tipo" data-campo="tipo_atencion" ${off}>${opciones(ETQ.tipo, f.tipo_atencion)}</select></div>
        <div class="campo"><label for="f-fecha">Fecha</label><input id="f-fecha" data-campo="fecha" type="date" value="${esc(f.fecha)}" ${esJefe() && p.editar ? '' : 'disabled'}></div>
      </div>
      <div class="fila">
        <div class="campo"><label for="f-acto">Acto</label><select id="f-acto" data-campo="acto" ${off}>${opciones(ETQ.acto, f.acto, '—')}</select></div>
        <div class="campo"><label for="f-lugar">Lugar</label><select id="f-lugar" data-campo="lugar" ${off}>${opciones(ETQ.lugar, f.lugar, '—')}</select></div>
      </div>
    </div>

    <div class="tarjeta">
      <h2>Equipos</h2>
      <div id="equipos">${(f.equipos.length ? f.equipos : [{}]).map(e => filaEquipo(e, off)).join('')}</div>
      ${p.editar ? '<button class="btn sec mini" id="agregar-equipo" type="button">+ Agregar equipo</button>' : ''}
    </div>

    <div class="tarjeta">
      <div class="campo"><label for="f-acc">Accesorios</label><textarea id="f-acc" data-campo="accesorios" ${off}>${esc(f.accesorios)}</textarea></div>
      <div class="campo"><label for="f-falla">Falla reportada</label><textarea id="f-falla" data-campo="falla_reportada" ${off}>${esc(f.falla_reportada)}</textarea></div>
      <div class="campo"><label for="f-trabajo">Descripción del trabajo</label><textarea id="f-trabajo" data-campo="descripcion_trabajo" style="min-height:8rem" ${off}>${esc(f.descripcion_trabajo)}</textarea></div>
      <div class="campo"><label for="f-obs">Observaciones</label><textarea id="f-obs" data-campo="observaciones" ${off}>${esc(f.observaciones)}</textarea></div>
    </div>

    <div class="tarjeta">
      <h2>Técnicos</h2>
      ${activos.length ? activos.map(t => `<div class="tecnico"><span>${esc(t.nombre)}${t.codigo ? ' <span class="tenue">(' + esc(t.codigo) + ')</span>' : ''}${t.usuario_id === miId ? ' <span class="chip e-asignado">tú</span>' : ''}</span>
        <span class="peq tenue">${t.hora_inicio ? 'Inicio ' + hora(t.hora_inicio) : 'Sin iniciar'}${t.hora_salida ? ' · Salida ' + hora(t.hora_salida) : ''}</span></div>`).join('') : '<p class="tenue">Sin técnico asignado.</p>'}
      ${p.gestionar ? '<button class="btn sec mini" id="editar-tecnicos" type="button" style="margin-top:.6rem">Asignar técnicos</button><div id="panel-tecnicos"></div>' : ''}
    </div>

    <div class="fila" style="margin-bottom:.8rem">
      <a class="btn sec" href="#/historial/${c.id}">Historial</a>
      <button class="btn sec" id="pdf" type="button">Ver / imprimir PDF</button>
      ${navigator.canShare ? '<button class="btn sec" id="compartir" type="button">Compartir PDF</button>' : ''}
    </div>

    <div class="acciones" id="acciones">
      ${p.acciones.includes('iniciar') ? '<button class="btn" data-accion="iniciar" type="button">Iniciar atención</button>' : ''}
      ${p.acciones.includes('salida') ? '<button class="btn" data-accion="salida" type="button">Marcar salida</button>' : ''}
      ${p.acciones.includes('terminar') ? '<button class="btn" data-accion="terminar" type="button">Terminar</button>' : ''}
      ${p.acciones.includes('reabrir') ? '<button class="btn sec" data-accion="reabrir" type="button">Reabrir</button>' : ''}
      ${p.acciones.includes('anular') ? '<button class="btn peligro" data-accion="anular" type="button">Anular</button>' : ''}
    </div>`;
  if (!p.acciones.length) $('#acciones').hidden = true;
  enlazarCaso();
}

function enviarCampo(campo, nuevo) {
  const c = ctx.caso; if (!c) return;
  let base = c.base[campo];
  const q = cola();
  const enVuelo = sincronizando && q[0] && q[0].tipo === 'patch' && q[0].caso_id === c.id && q[0].cuerpo.cambios[campo];
  if (enVuelo) base = q[0].cuerpo.cambios[campo].nuevo;     // el anterior aún no confirma: el nuevo parte de él
  c.campos[campo] = nuevo;
  guardarCache({ ...c, campos: c.campos });
  const existente = q.find((it, i) => it.tipo === 'patch' && it.caso_id === c.id && it.cuerpo.cambios[campo] && !(i === 0 && sincronizando));
  if (existente) { existente.cuerpo.cambios[campo].nuevo = nuevo; store.set('outbox', q); actualizarBanner(); sincronizar(); return; }
  encolar({ tipo: 'patch', metodo: 'PATCH', ruta: '/casos/' + c.id, caso_id: c.id, cuerpo: { cambios: { [campo]: { base, nuevo } } } });
}

const leerEquipos = () => $$('#equipos .equipo').map(r => Object.fromEntries($$('input', r).map(i => [i.dataset.eq, i.value.trim()])));

function enlazarCaso() {
  const v = vista();
  v.onchange = ev => {
    const t = ev.target;
    if (t.dataset?.campo) enviarCampo(t.dataset.campo, t.value === '' && ['acto', 'lugar'].includes(t.dataset.campo) ? null : t.value);
    else if (t.dataset?.eq) enviarCampo('equipos', leerEquipos().filter(e => e.marca || e.modelo || e.serie));
  };
  v.onfocusout = () => setTimeout(() => { if (ctx.repintar && !(document.activeElement && vista().contains(document.activeElement) && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName))) pintarCaso(); }, 150);
  v.onclick = async ev => {
    const b = ev.target.closest('button'); if (!b) return;
    if (b.id === 'agregar-equipo') { $('#equipos').insertAdjacentHTML('beforeend', filaEquipo({}, '')); $$('#equipos .equipo input').at(-3)?.focus(); }
    else if (b.dataset.quitar !== undefined) { b.closest('.equipo').remove(); enviarCampo('equipos', leerEquipos().filter(e => e.marca || e.modelo || e.serie)); }
    else if (b.dataset.resolver) resolverConflicto(b.closest('[data-conflicto]').dataset.conflicto, b.dataset.resolver);
    else if (b.dataset.accion) await accion(b.dataset.accion);
    else if (b.id === 'cambiar-cliente') panelCliente();
    else if (b.id === 'editar-tecnicos') panelTecnicos();
    else if (b.id === 'pdf') await pdf(false);
    else if (b.id === 'compartir') await pdf(true);
  };
}

function resolverConflicto(campo, quien) {
  const lista = store.get('conflictos', []);
  const k = lista.find(x => x.caso_id === ctx.casoId && x.campo === campo); if (!k) return;
  store.set('conflictos', lista.filter(x => x !== k && !(x.caso_id === k.caso_id && x.campo === k.campo)));
  ctx.caso.base[campo] = k.actual;
  if (quien === 'ellos') ctx.caso.campos[campo] = k.actual;
  else enviarCampo(campo, k.mio);
  actualizarBanner(); pintarCaso();
}

async function accion(nombre) {
  const id = ctx.casoId;
  if (nombre === 'iniciar' || nombre === 'salida') {
    const ahora = new Date().toISOString();
    const t = ctx.caso.tecnicos.find(x => x.usuario_id === sesion.usuario.id && !x.retirado);
    if (t) {                                             // se ve al instante; el servidor confirma después
      if (nombre === 'iniciar') { t.hora_inicio = ahora; if (ctx.caso.estado === 'asignado') ctx.caso.estado = 'en_atencion'; }
      else t.hora_salida = ahora;
      ctx.caso.permisos.acciones = ctx.caso.permisos.acciones.filter(a => a !== nombre);
      if (nombre === 'iniciar') ctx.caso.permisos.acciones.unshift('salida');
      guardarCache(ctx.caso); pintarCaso();
    }
    encolar({ tipo: 'accion', metodo: 'POST', ruta: `/casos/${id}/${nombre}`, caso_id: id, cuerpo: { ocurrio_en: ahora } });
    return;
  }
  let cuerpo = {};
  if (nombre === 'reabrir' || nombre === 'anular') {
    const motivo = prompt(nombre === 'anular' ? 'Motivo de la anulación:' : 'Motivo para reabrir el caso:');
    if (!motivo || !motivo.trim()) return;
    cuerpo = { motivo: motivo.trim() };
    if (nombre === 'anular' && !confirm('Un caso anulado no se puede volver a abrir. ¿Anular?')) return;
  }
  await sincronizar();
  if (cola().some(it => it.caso_id === id)) { avisar('Primero deben enviarse tus cambios guardados (revisa la conexión).', 'error'); return; }
  try {
    const caso = await api('POST', `/casos/${id}/${nombre}`, cuerpo);
    aplicarRespuesta(caso); ctx.caso = { ...caso, base: clonar(caso.campos), campos: clonar(caso.campos) }; pintarCaso();
    avisar({ terminar: 'Caso terminado.', reabrir: 'Caso reabierto.', anular: 'Caso anulado.' }[nombre]);
  } catch (e) { avisar(e.red ? 'Necesitas conexión para esto.' : e.message, 'error'); }
}

async function pdf(compartir) {
  try {
    await sincronizar();
    const r = await fetch(`/api/v1/casos/${ctx.casoId}/pdf?copia=ambas`, { headers: { Authorization: 'Bearer ' + sesion.token } });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'No se pudo generar el PDF.');
    const blob = await r.blob();
    const nombre = `caso-${ctx.caso.numero_interno}.pdf`;
    if (compartir) {
      const archivo = new File([blob], nombre, { type: 'application/pdf' });
      if (navigator.canShare && navigator.canShare({ files: [archivo] })) { await navigator.share({ files: [archivo], title: nombre }); return; }
    }
    const url = URL.createObjectURL(blob);
    const w = window.open(url, '_blank');
    if (!w) { const a = document.createElement('a'); a.href = url; a.download = nombre; document.body.appendChild(a); a.click(); a.remove(); }
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (e) { avisar(e.name === 'TypeError' || e.red ? 'Necesitas conexión para generar el PDF.' : e.message, 'error'); }
}

function panelCliente() {
  const cont = $('#buscar-cliente');
  cont.innerHTML = '<input type="search" id="bc" placeholder="Buscar cliente por nombre o RUC" style="margin-top:.5rem"><div id="res-cliente"></div>';
  const buscar = debounce(async () => {
    const r = await api('GET', '/clientes?q=' + encodeURIComponent($('#bc').value)).catch(() => ({ clientes: [] }));
    $('#res-cliente').innerHTML = r.clientes.map(x => `<button type="button" class="btn sec ancho" style="margin-top:.4rem;text-align:left;justify-content:flex-start" data-cli="${x.id}">${esc(x.razon_social)} <span class="tenue">${esc(x.ruc || '')}</span></button>`).join('');
  }, 250);
  $('#bc').oninput = buscar; buscar();
  cont.onclick = async ev => {
    const b = ev.target.closest('[data-cli]'); if (!b) return;
    try {
      await sincronizar();
      const r = await api('PATCH', '/casos/' + ctx.casoId, { cambios: { cliente_id: { base: ctx.caso.campos.cliente_id, nuevo: +b.dataset.cli } } });
      ctx.caso = { ...r.caso, base: clonar(r.caso.campos), campos: clonar(r.caso.campos) }; guardarCache(r.caso); pintarCaso();
    } catch (e) { avisar(e.red ? 'Necesitas conexión para cambiar el cliente.' : e.message, 'error'); }
  };
}

async function panelTecnicos() {
  const cont = $('#panel-tecnicos');
  try {
    const r = await api('GET', '/tecnicos');
    const asignados = new Set(ctx.caso.tecnicos.filter(t => !t.retirado).map(t => t.usuario_id));
    cont.innerHTML = r.tecnicos.map(t => `<label class="check"><input type="checkbox" value="${t.id}" ${asignados.has(t.id) ? 'checked' : ''}> ${esc(t.nombre)}${t.codigo ? ' (' + esc(t.codigo) + ')' : ''}</label>`).join('') +
      '<button class="btn mini" id="guardar-tecnicos" type="button">Guardar técnicos</button>';
    $('#guardar-tecnicos').onclick = async () => {
      try {
        const caso = await api('PUT', `/casos/${ctx.casoId}/tecnicos`, { tecnicos: $$('input:checked', cont).map(i => +i.value) });
        aplicarRespuesta(caso); ctx.caso = { ...caso, base: clonar(caso.campos), campos: clonar(caso.campos) }; pintarCaso();
        avisar('Técnicos actualizados.');
      } catch (e) { avisar(e.red ? 'Necesitas conexión para asignar técnicos.' : e.message, 'error'); }
    };
  } catch (e) { cont.innerHTML = `<p class="peq" style="color:var(--rojo)">${esc(e.red ? 'Necesitas conexión para asignar técnicos.' : e.message)}</p>`; }
}

// Actualiza el caso abierto con lo que hagan otras personas (si no estás escribiendo).
setInterval(async () => {
  if (!ctx.casoId || !sesion || sincronizando || cola().some(i => i.caso_id === ctx.casoId) || document.hidden) return;
  const a = document.activeElement;
  if (a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) && vista().contains(a)) return;
  try {
    const caso = await api('GET', '/casos/' + ctx.casoId);
    if (ctx.caso && caso.actualizado !== ctx.caso.actualizado) { guardarCache(caso); ctx.caso = { ...caso, base: clonar(caso.campos), campos: clonar(caso.campos) }; pintarCaso(); }
  } catch { /* sin señal: se intenta luego */ }
}, 20000);

/* ------------------------------------------------------------------ nuevo caso (jefe de servicio) */
async function vistaNuevo() {
  if (!esJefe()) { location.hash = '#/'; return; }
  barra('Nuevo caso', { atras: '#/' });
  let cliente = null;
  vista().innerHTML = `
    <div class="tarjeta"><h2>Cliente</h2>
      <div id="elegido" class="peq tenue">Ningún cliente elegido.</div>
      <input type="search" id="bc" placeholder="Buscar cliente por nombre o RUC" style="margin-top:.5rem">
      <div id="res-cliente"></div>
      <a href="#/cliente/nuevo" class="btn sec mini" style="margin-top:.6rem">+ Crear cliente nuevo</a></div>
    <div class="tarjeta"><h2>Atención</h2>
      <div class="fila"><div class="campo"><label for="n-tipo">Tipo</label><select id="n-tipo">${opciones(ETQ.tipo, 'servicio')}</select></div>
      <div class="campo"><label for="n-ot">Ref./O.T. N°</label><input id="n-ot" type="text"></div></div>
      <div class="campo"><label for="n-aten">Atención (contacto)</label><input id="n-aten" type="text"></div>
      <div class="campo"><label for="n-falla">Falla reportada</label><textarea id="n-falla"></textarea></div></div>
    <div class="tarjeta"><h2>Técnicos</h2><div id="n-tecnicos" class="tenue peq">Cargando…</div></div>
    <button class="btn ancho" id="crear" type="button">Crear caso</button>`;
  const buscar = debounce(async () => {
    const r = await api('GET', '/clientes?q=' + encodeURIComponent($('#bc').value)).catch(() => ({ clientes: [] }));
    $('#res-cliente').innerHTML = r.clientes.map(x => `<button type="button" class="btn sec ancho" style="margin-top:.4rem;text-align:left;justify-content:flex-start" data-cli='${esc(JSON.stringify(x))}'>${esc(x.razon_social)} <span class="tenue">${esc(x.ruc || '')}</span></button>`).join('');
  }, 250);
  $('#bc').oninput = buscar; buscar();
  $('#res-cliente').onclick = ev => {
    const b = ev.target.closest('[data-cli]'); if (!b) return;
    cliente = JSON.parse(b.dataset.cli);
    $('#elegido').innerHTML = `<b style="color:var(--tinta)">${esc(cliente.razon_social)}</b> ${esc(cliente.ruc || '')}`;
  };
  api('GET', '/tecnicos').then(r => {
    $('#n-tecnicos').innerHTML = r.tecnicos.map(t => `<label class="check"><input type="checkbox" value="${t.id}"> ${esc(t.nombre)}${t.codigo ? ' (' + esc(t.codigo) + ')' : ''}</label>`).join('') || 'No hay técnicos registrados (pantalla Personal).';
  }).catch(e => { $('#n-tecnicos').textContent = e.message; });
  $('#crear').onclick = async () => {
    if (!cliente) { avisar('Elige un cliente.', 'error'); return; }
    try {
      const caso = await api('POST', '/casos', { cliente_id: cliente.id, tipo_atencion: $('#n-tipo').value, referencia_ot: $('#n-ot').value,
        atencion: $('#n-aten').value, falla_reportada: $('#n-falla').value, tecnicos: $$('#n-tecnicos input:checked').map(i => +i.value) });
      guardarCache(caso); location.hash = '#/caso/' + caso.id;
    } catch (e) { avisar(e.red ? 'Necesitas conexión para crear un caso.' : e.message, 'error'); }
  };
}

/* ------------------------------------------------------------------ clientes */
async function vistaClientes() {
  if (!esGestion()) { location.hash = '#/'; return; }
  barra('Clientes');
  vista().innerHTML = `<input type="search" id="bc" placeholder="Buscar por nombre o RUC" aria-label="Buscar cliente">
    <a class="btn ancho" href="#/cliente/nuevo" style="margin:.8rem 0">+ Nuevo cliente</a><div id="lista-clientes"></div>`;
  const cargar = debounce(async () => {
    const r = await api('GET', '/clientes?q=' + encodeURIComponent($('#bc').value));
    $('#lista-clientes').innerHTML = r.clientes.map(c => `<a class="caso" href="#/cliente/${c.id}"><span class="cliente">${esc(c.razon_social)}</span>
      <div class="peq tenue">${c.ruc ? 'RUC ' + esc(c.ruc) : 'Sin RUC'}${c.telefono ? ' · ' + esc(c.telefono) : ''}</div></a>`).join('') || '<div class="tarjeta vacio">Sin resultados.</div>';
  }, 250);
  $('#bc').oninput = cargar; cargar();
}

async function vistaCliente(id) {
  if (!esGestion()) { location.hash = '#/'; return; }
  barra(id === 'nuevo' ? 'Nuevo cliente' : 'Cliente', { atras: '#/clientes' });
  let c = { razon_social: '', ruc: '', direccion: '', telefono: '' };
  if (id !== 'nuevo') c = (await api('GET', '/clientes/' + id)).cliente;
  vista().innerHTML = `<form class="tarjeta" id="f-cli">
    <div class="campo"><label for="c-razon">Razón social o nombre</label><input id="c-razon" type="text" required value="${esc(c.razon_social)}"></div>
    <div class="campo"><label for="c-ruc">RUC (11 dígitos)</label><input id="c-ruc" type="text" inputmode="numeric" maxlength="11" value="${esc(c.ruc)}"></div>
    <div class="campo"><label for="c-dir">Dirección</label><input id="c-dir" type="text" value="${esc(c.direccion)}"></div>
    <div class="campo"><label for="c-tel">Teléfono</label><input id="c-tel" type="text" inputmode="tel" value="${esc(c.telefono)}"></div>
    <button class="btn ancho" type="submit">Guardar</button></form>`;
  $('#f-cli').onsubmit = async ev => {
    ev.preventDefault();
    const cuerpo = { razon_social: $('#c-razon').value, ruc: $('#c-ruc').value, direccion: $('#c-dir').value, telefono: $('#c-tel').value };
    try {
      if (id === 'nuevo') await api('POST', '/clientes', cuerpo); else await api('PATCH', '/clientes/' + id, cuerpo);
      avisar('Cliente guardado.'); history.back();
    } catch (e) { avisar(e.red ? 'Necesitas conexión para guardar.' : e.message, 'error'); }
  };
}

/* ------------------------------------------------------------------ personal (jefe de servicio) */
async function vistaPersonal() {
  if (!esJefe()) { location.hash = '#/'; return; }
  barra('Personal');
  const r = await api('GET', '/personal');
  vista().innerHTML = `<p class="tenue peq">Las personas se crean en el inventario (pantalla Usuarios). Aquí se les da su papel en servicio técnico.</p>` +
    r.personal.map(p => `<div class="tarjeta" data-uid="${p.id}"><b>${esc(p.nombre)}</b> <span class="tenue peq">(${esc(p.usuario)})</span>
      <div class="fila" style="margin-top:.5rem"><div><label>Papel</label><select data-f="rol">${opciones(ETQ.rol, p.personal_activo ? p.rol : '', 'Sin acceso')}</select></div>
      <div><label>Código</label><input data-f="codigo" type="text" maxlength="20" value="${esc(p.codigo || '')}"></div></div>
      <button class="btn sec mini" data-guardar type="button" style="margin-top:.6rem">Guardar</button></div>`).join('');
  vista().onclick = async ev => {
    const b = ev.target.closest('[data-guardar]'); if (!b) return;
    const t = b.closest('[data-uid]');
    try {
      await api('PUT', '/personal/' + t.dataset.uid, { rol: $('[data-f=rol]', t).value || null, codigo: $('[data-f=codigo]', t).value });
      avisar('Guardado.');
    } catch (e) { avisar(e.red ? 'Necesitas conexión para guardar.' : e.message, 'error'); }
  };
}

/* ------------------------------------------------------------------ historial */
function textoHistorial(h) {
  const r = (v, n = 140) => v ? esc(v.length > n ? v.slice(0, n) + '…' : v) : '(vacío)';
  switch (h.accion) {
    case 'creado': return 'creó el caso';
    case 'campo': return `cambió «${ETQ.campo[h.campo] || h.campo}»<div class="valor">${r(h.anterior)} → ${r(h.nuevo)}</div>`;
    case 'estado': return `cambió el estado: ${esc(ETQ.estado[h.anterior] || h.anterior)} → ${esc((h.nuevo || '').split(' — ').map((x, i) => i ? x : (ETQ.estado[x] || x)).join(' — '))}`;
    case 'tecnico_asignado': return `asignó a ${esc(h.nuevo)}`;
    case 'tecnico_retirado': return `retiró a ${esc(h.nuevo)}`;
    case 'inicio': return `inició la atención (${hora(h.nuevo)})`;
    case 'salida': return `marcó su salida (${hora(h.nuevo)})`;
    default: return esc(h.accion);
  }
}

async function vistaHistorial(id) {
  barra('Historial', { atras: '#/caso/' + id });
  const r = await api('GET', `/casos/${id}/historial`);
  vista().innerHTML = r.historial.map(h => `<div class="hist"><div class="cuando">${fechaHora(h.fecha)} · ${esc(h.usuario || 'sistema')}</div><div>${textoHistorial(h)}</div></div>`).join('') || '<div class="vacio">Sin movimientos.</div>';
}

/* ------------------------------------------------------------------ arranque */
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => { /* sin SW también funciona */ });
actualizarBanner();
enrutar();
sincronizar();
