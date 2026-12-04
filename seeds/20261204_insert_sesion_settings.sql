-- ----------------------------------------------------------------------------
-- SEED · 2026-12-04 · Tarea DevTeam 1962 · insert_sesion_settings
-- Configuración del cierre de sesión (Configuración → Sesión y seguridad).
-- Idempotente (INSERT IGNORE): no pisa valores ya ajustados.
-- ----------------------------------------------------------------------------
INSERT IGNORE INTO settings (`key`, `value`, detail, updated_at) VALUES ('sesion_inactividad_minutos', '30', 'Minutos sin actividad tras los cuales la sesión se cierra y pide ingresar de nuevo (5 a 720).', NOW());
INSERT IGNORE INTO settings (`key`, `value`, detail, updated_at) VALUES ('sesion_cerrar_con_navegador', 'true', 'Cerrar la sesión cuando se cierran todas las pestañas de la intranet o el navegador (true/false).', NOW());
