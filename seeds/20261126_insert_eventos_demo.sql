-- ----------------------------------------------------------------------------
-- SEED · 2026-11-26 · Tarea DevTeam 1837 · insert_eventos_demo
-- Eventos de ejemplo [DEMO] con fechas relativas al día en que se cargan (dos
-- de HOY, para ver el calendario y el correo diario desde el primer ingreso).
-- Se eliminan desde Calendario y mailing cuando ya no se necesiten.
-- Motor: MySQL 8. Idempotente. Requiere migraciones/ aplicadas.
-- ----------------------------------------------------------------------------
INSERT INTO calendar_events (event_date, event_time, category, title, description, created_at) SELECT DATE_ADD(CURDATE(), INTERVAL 0 DAY), '08:00:00', 'diaria', '[DEMO] Seguimiento diario de proyectos', 'Revisión de avances del día.', NOW() FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM calendar_events WHERE title = '[DEMO] Seguimiento diario de proyectos');
INSERT INTO calendar_events (event_date, event_time, category, title, description, created_at) SELECT DATE_ADD(CURDATE(), INTERVAL 0 DAY), '08:00:00', 'recordatorio', '[DEMO] Actualizar matriz de riesgos', 'Evento de hoy para probar el correo diario.', NOW() FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM calendar_events WHERE title = '[DEMO] Actualizar matriz de riesgos');
INSERT INTO calendar_events (event_date, event_time, category, title, description, created_at) SELECT DATE_ADD(CURDATE(), INTERVAL 1 DAY), '08:00:00', 'semanal', '[DEMO] Revisión semanal de señales', 'Comité de seguimiento.', NOW() FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM calendar_events WHERE title = '[DEMO] Revisión semanal de señales');
INSERT INTO calendar_events (event_date, event_time, category, title, description, created_at) SELECT DATE_ADD(CURDATE(), INTERVAL 3 DAY), '08:00:00', 'matricula', '[DEMO] Límite de matrícula', 'Cierre de solicitudes de matrícula.', NOW() FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM calendar_events WHERE title = '[DEMO] Límite de matrícula');
INSERT INTO calendar_events (event_date, event_time, category, title, description, created_at) SELECT DATE_ADD(CURDATE(), INTERVAL 7 DAY), '08:00:00', 'mensual', '[DEMO] Mesa de información', 'Reunión mensual de portafolio.', NOW() FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM calendar_events WHERE title = '[DEMO] Mesa de información');
INSERT INTO calendar_events (event_date, event_time, category, title, description, created_at) SELECT DATE_ADD(CURDATE(), INTERVAL 14 DAY), '08:00:00', 'cierre', '[DEMO] Cierre de costos', 'El tablero corre a las 4 p. m.', NOW() FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM calendar_events WHERE title = '[DEMO] Cierre de costos');
