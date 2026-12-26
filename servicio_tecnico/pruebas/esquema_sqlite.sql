-- SOLO para las pruebas locales sobre SQLite (el esquema real de PostgreSQL está en db/001_servicio_tecnico.sql).
CREATE TABLE usuarios (id INTEGER PRIMARY KEY AUTOINCREMENT, usuario TEXT UNIQUE NOT NULL, nombre TEXT NOT NULL,
  clave_hash TEXT NOT NULL, rol TEXT NOT NULL, activo INTEGER NOT NULL DEFAULT 1);
CREATE TABLE clientes (id INTEGER PRIMARY KEY AUTOINCREMENT, razon_social TEXT NOT NULL, ruc TEXT UNIQUE, direccion TEXT, telefono TEXT,
  creado TEXT, actualizado TEXT);
CREATE TABLE personal (usuario_id INTEGER PRIMARY KEY REFERENCES usuarios(id), rol TEXT NOT NULL
  CHECK (rol IN ('jefe','tecnico','administracion')), codigo TEXT, activo INTEGER NOT NULL DEFAULT 1);
CREATE TABLE tokens (id INTEGER PRIMARY KEY AUTOINCREMENT, token_hash TEXT UNIQUE NOT NULL, usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
  dispositivo TEXT, creado TEXT, expira TEXT NOT NULL, revocado_en TEXT);
CREATE TABLE casos (id INTEGER PRIMARY KEY AUTOINCREMENT, cliente_id INTEGER NOT NULL REFERENCES clientes(id), atencion TEXT, referencia_ot TEXT,
  tipo_atencion TEXT NOT NULL DEFAULT 'servicio' CHECK (tipo_atencion IN ('servicio','alquiler','contrato','garantia','demo','prestamo')),
  acto TEXT CHECK (acto IN ('recepcion','entrega')), lugar TEXT CHECK (lugar IN ('local_ms','on_site')), fecha TEXT NOT NULL,
  accesorios TEXT, falla_reportada TEXT, descripcion_trabajo TEXT, observaciones TEXT,
  estado TEXT NOT NULL DEFAULT 'abierto' CHECK (estado IN ('abierto','asignado','en_atencion','terminado','firmado','anulado')),
  anulado_motivo TEXT, creado_por INTEGER NOT NULL REFERENCES usuarios(id), creado TEXT, actualizado TEXT);
CREATE TABLE caso_equipos (id INTEGER PRIMARY KEY AUTOINCREMENT, caso_id INTEGER NOT NULL REFERENCES casos(id) ON DELETE CASCADE,
  orden INTEGER NOT NULL, marca TEXT, modelo TEXT, serie TEXT);
CREATE TABLE asignaciones (id INTEGER PRIMARY KEY AUTOINCREMENT, caso_id INTEGER NOT NULL REFERENCES casos(id) ON DELETE CASCADE,
  tecnico_id INTEGER NOT NULL REFERENCES usuarios(id), asignado_por INTEGER REFERENCES usuarios(id), asignado_en TEXT, retirado_en TEXT,
  hora_inicio TEXT, hora_salida TEXT, UNIQUE (caso_id, tecnico_id));
CREATE TABLE historial (id INTEGER PRIMARY KEY AUTOINCREMENT, caso_id INTEGER NOT NULL REFERENCES casos(id) ON DELETE CASCADE,
  usuario_id INTEGER REFERENCES usuarios(id), fecha TEXT, accion TEXT NOT NULL, campo TEXT, anterior TEXT, nuevo TEXT);
