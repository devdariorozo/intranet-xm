-- ----------------------------------------------------------------------------
-- SEED · 2026-12-04 · Tarea DevTeam 1962 · insert_calendario_publico_settings
-- Enlace público del calendario (solo lectura, sin iniciar sesión) para el
-- cliente externo. Aprobado por el Coordinador de Desarrollo el 03/12/2026.
-- Nace DESACTIVADO; la clave la genera la app al arrancar (como secret_key).
-- Idempotente (INSERT IGNORE): no pisa valores ya ajustados.
-- ----------------------------------------------------------------------------
INSERT IGNORE INTO settings (`key`, `value`, detail, updated_at) VALUES ('calendario_publico_activo', 'false', 'Enlace público del calendario (solo lectura, sin iniciar sesión) activo (true) o desactivado (false).', NOW());
INSERT IGNORE INTO settings (`key`, `value`, detail, updated_at) VALUES ('calendario_publico_clave', '', 'Clave aleatoria del enlace público del calendario. La genera la app; regenerarla invalida el enlace anterior.', NOW());
