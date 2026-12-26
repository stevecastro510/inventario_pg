-- Permisos mínimos de la cuenta "servicio_app" (la crea instalar_servicio.py).

GRANT USAGE ON SCHEMA servicio_tecnico, comun TO servicio_app;

GRANT SELECT, INSERT, UPDATE ON
  servicio_tecnico.personal, servicio_tecnico.tokens, servicio_tecnico.casos,
  servicio_tecnico.asignaciones, servicio_tecnico.historial TO servicio_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON servicio_tecnico.caso_equipos TO servicio_app;

-- Login compartido: necesita leer los usuarios (incluida la clave cifrada) para verificar la contraseña.
GRANT SELECT ON comun.usuarios TO servicio_app;
GRANT SELECT, INSERT, UPDATE ON comun.clientes TO servicio_app;

-- Solo las secuencias de las tablas que la cuenta puede insertar.
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA servicio_tecnico TO servicio_app;
GRANT USAGE, SELECT ON SEQUENCE comun.clientes_id_seq TO servicio_app;

ALTER ROLE servicio_app SET search_path = servicio_tecnico, comun;
