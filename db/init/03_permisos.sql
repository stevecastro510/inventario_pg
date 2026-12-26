-- Permisos mínimos por rol. Se ejecuta después de crear el esquema.

-- ---------------------------------------------------------------- aplicación de inventario
GRANT USAGE ON SCHEMA comun, inventario TO inventario_app;

GRANT SELECT, INSERT ON inventario.categorias, inventario.marcas TO inventario_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON inventario.productos TO inventario_app;
GRANT SELECT, INSERT, UPDATE ON inventario.existencias, inventario.prestamos TO inventario_app;
-- Los movimientos son un registro de auditoría: la aplicación solo agrega y consulta.
GRANT SELECT, INSERT ON inventario.movimientos TO inventario_app;
GRANT SELECT, INSERT, UPDATE ON comun.usuarios TO inventario_app;
GRANT SELECT ON inventario.v_productos, inventario.v_existencias, comun.v_usuarios TO inventario_app;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA comun, inventario TO inventario_app;

ALTER ROLE inventario_app SET search_path = inventario, comun;

-- ---------------------------------------------------------------- otros programas
GRANT USAGE ON SCHEMA comun, inventario TO rol_lectura;
GRANT SELECT ON inventario.v_productos, inventario.v_existencias, comun.v_usuarios TO rol_lectura;

GRANT rol_lectura TO rol_movimientos;

-- Las funciones son ejecutables por todos por defecto: se restringe.
REVOKE ALL ON FUNCTION inventario.registrar_movimiento(BIGINT, TEXT, INTEGER, BIGINT, TEXT, TEXT, TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION inventario.registrar_movimiento(BIGINT, TEXT, INTEGER, BIGINT, TEXT, TEXT, TEXT)
  TO rol_movimientos, inventario_app;
