-- ----------------------------------------------------------------------------
-- 2026-12-04 · Tarea DevTeam 1962 · create_tbl_sesion
-- Sesiones de inicio del lado del servidor: la cookie del navegador solo lleva
-- un identificador aleatorio (aquí su huella SHA-256). Permite cerrar la sesión
-- de verdad al salir, por inactividad o al cerrar todas las pestañas/navegador.
-- Motor: MySQL 8 · utf8mb4. Idempotente (CREATE TABLE IF NOT EXISTS).
-- QA/PRO: aplicar ANTES de desplegar el código (BD -> Cloud).
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS `tbl_sesion` (
  `ses_id` varchar(64) NOT NULL COMMENT 'SHA-256 del identificador que lleva la cookie',
  `ses_usuario_id` int NOT NULL,
  `ses_creada_at` datetime NOT NULL COMMENT 'Inicio de sesión (hora de Colombia)',
  `ses_actividad_at` datetime NOT NULL COMMENT 'Última acción del usuario (para la inactividad)',
  `ses_pulso_at` datetime NOT NULL COMMENT 'Última señal de una pestaña abierta',
  `ses_cierre_pendiente_at` datetime DEFAULT NULL COMMENT 'Una pestaña avisó que se cerró; si nadie responde, se cierra',
  `ses_cerrada_at` datetime DEFAULT NULL,
  `ses_motivo` varchar(30) DEFAULT NULL COMMENT 'salida | inactividad | navegador_cerrado | usuario_inactivo',
  `ses_ip` varchar(45) NOT NULL DEFAULT '',
  `ses_agente` varchar(200) NOT NULL DEFAULT '',
  PRIMARY KEY (`ses_id`),
  KEY `ix_tbl_sesion_ses_usuario_id` (`ses_usuario_id`),
  KEY `ix_tbl_sesion_ses_cerrada_at` (`ses_cerrada_at`),
  CONSTRAINT `fk_ses_usuario` FOREIGN KEY (`ses_usuario_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
