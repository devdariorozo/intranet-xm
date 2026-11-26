-- ----------------------------------------------------------------------------
-- 2026-11-26 · Tarea DevTeam 1837 · create_esquema_inicial
-- Esquema COMPLETO de la intranet (punto inicial: el sistema arranca limpio).
-- Reemplaza todas las migraciones anteriores. 16 tablas, en orden de dependencia
-- (llaves foráneas). Solo estructura: los datos base (roles, configuración,
-- cuenta Superadministrador, calendario de ejemplo) van en seeds/.
-- Motor: MySQL 8 · utf8mb4. Idempotente (CREATE TABLE IF NOT EXISTS).
-- QA/PRO: base VACÍA; aplicar este archivo y luego los de seeds/, ANTES de
-- desplegar el código (BD -> Cloud).
-- ----------------------------------------------------------------------------

-- tbl_migration: Control de migraciones aplicadas (archivo, huella SHA-256, fecha y usuario).
CREATE TABLE IF NOT EXISTS `tbl_migration` (
  `mig_id` int NOT NULL AUTO_INCREMENT,
  `mig_file` varchar(190) COLLATE utf8mb4_unicode_ci NOT NULL COMMENT 'Nombre del archivo en migraciones/',
  `mig_checksum` char(64) COLLATE utf8mb4_unicode_ci NOT NULL COMMENT 'SHA-256 del contenido aplicado',
  `mig_applied_at` datetime NOT NULL COMMENT 'Fecha y hora de aplicación',
  `mig_applied_by` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL COMMENT 'Usuario de base de datos que la aplicó',
  PRIMARY KEY (`mig_id`),
  UNIQUE KEY `uq_tbl_migration_mig_file` (`mig_file`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- tbl_rol: Roles. El id es el rango: 1 = mayor jerarquía.
CREATE TABLE IF NOT EXISTS `tbl_rol` (
  `rol_id` int NOT NULL AUTO_INCREMENT COMMENT 'Rango: 1 = mayor; menor id = más privilegios',
  `rol_nombre` varchar(80) NOT NULL,
  `rol_creado` datetime NOT NULL,
  PRIMARY KEY (`rol_id`),
  UNIQUE KEY `uq_rol_nombre` (`rol_nombre`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- tbl_rol_permiso: Matriz de permisos por rol (módulo + acción).
CREATE TABLE IF NOT EXISTS `tbl_rol_permiso` (
  `rpe_id` int NOT NULL AUTO_INCREMENT,
  `rol_id` int NOT NULL,
  `rpe_modulo` varchar(40) NOT NULL COMMENT 'Módulo del menú (app/permisos.py: MODULOS)',
  `rpe_accion` varchar(20) NOT NULL COMMENT 'ver | crear | editar | eliminar',
  PRIMARY KEY (`rpe_id`),
  UNIQUE KEY `uq_rpe_rol_modulo_accion` (`rol_id`,`rpe_modulo`,`rpe_accion`),
  KEY `ix_rpe_rol` (`rol_id`),
  CONSTRAINT `fk_rpe_rol` FOREIGN KEY (`rol_id`) REFERENCES `tbl_rol` (`rol_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- users: Usuarios: rol (llave foránea), bloqueo por intentos fallidos y borrado lógico.
CREATE TABLE IF NOT EXISTS `users` (
  `id` int NOT NULL AUTO_INCREMENT,
  `email` varchar(255) NOT NULL,
  `full_name` varchar(255) NOT NULL,
  `password_hash` varchar(255) NOT NULL,
  `operative_role` enum('facilitador','gestor','ambos') NOT NULL,
  `theme` enum('system','light','dark') NOT NULL,
  `avatar_path` varchar(255) NOT NULL,
  `is_active` tinyint(1) NOT NULL,
  `ai_access` tinyint(1) NOT NULL,
  `created_at` datetime NOT NULL,
  `last_login` datetime DEFAULT NULL,
  `login_fallidos` int NOT NULL DEFAULT '0',
  `login_bloqueado_hasta` datetime DEFAULT NULL,
  `last_seen_at` datetime DEFAULT NULL,
  `deleted_at` datetime DEFAULT NULL,
  `rol_id` int NOT NULL DEFAULT '3',
  PRIMARY KEY (`id`),
  UNIQUE KEY `ix_users_email` (`email`),
  KEY `ix_users_rol_id` (`rol_id`),
  CONSTRAINT `fk_users_rol` FOREIGN KEY (`rol_id`) REFERENCES `tbl_rol` (`rol_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- settings: Configuración funcional (clave, valor y descripción).
CREATE TABLE IF NOT EXISTS `settings` (
  `key` varchar(190) NOT NULL,
  `value` text,
  `updated_by` int DEFAULT NULL,
  `detail` text,
  `updated_at` datetime NOT NULL,
  PRIMARY KEY (`key`),
  KEY `updated_by` (`updated_by`),
  CONSTRAINT `settings_ibfk_1` FOREIGN KEY (`updated_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- tbl_auditoria_config: Historial de cambios de configuración (secretos enmascarados).
CREATE TABLE IF NOT EXISTS `tbl_auditoria_config` (
  `aud_id` int NOT NULL AUTO_INCREMENT,
  `aud_clave` varchar(80) NOT NULL COMMENT 'Clave de settings',
  `aud_anterior` longtext COMMENT 'Valor anterior (enmascarado si es secreto)',
  `aud_nuevo` longtext COMMENT 'Valor nuevo (enmascarado si es secreto)',
  `aud_usuario_id` int DEFAULT NULL COMMENT 'Quién lo cambió (NULL = base de datos o sistema)',
  `aud_origen` varchar(20) NOT NULL COMMENT 'pantalla | base de datos | sistema',
  `aud_fecha` datetime NOT NULL,
  PRIMARY KEY (`aud_id`),
  KEY `ix_aud_fecha` (`aud_fecha`),
  KEY `ix_aud_clave` (`aud_clave`),
  KEY `fk_aud_usuario` (`aud_usuario_id`),
  CONSTRAINT `fk_aud_usuario` FOREIGN KEY (`aud_usuario_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- tbl_ejecucion: Una ejecución por tarea programada y día (el correo diario nunca sale doble).
CREATE TABLE IF NOT EXISTS `tbl_ejecucion` (
  `eje_id` int NOT NULL AUTO_INCREMENT,
  `eje_tarea` varchar(60) NOT NULL COMMENT 'Ej. correo_diario',
  `eje_fecha` date NOT NULL COMMENT 'Día de la ejecución (hora de Colombia)',
  `eje_instancia` varchar(120) NOT NULL DEFAULT '' COMMENT 'Pod que la ejecutó',
  `eje_creado` datetime NOT NULL,
  PRIMARY KEY (`eje_id`),
  UNIQUE KEY `uq_eje_tarea_fecha` (`eje_tarea`,`eje_fecha`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- chat_suggestions: Preguntas sugeridas del asistente.
CREATE TABLE IF NOT EXISTS `chat_suggestions` (
  `id` int NOT NULL AUTO_INCREMENT,
  `text` varchar(255) NOT NULL,
  `order` int NOT NULL,
  `is_active` tinyint(1) NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- chat_messages: Historial de conversación del asistente por usuario.
CREATE TABLE IF NOT EXISTS `chat_messages` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_id` int NOT NULL,
  `role` varchar(255) NOT NULL,
  `content` text,
  `sources` varchar(255) NOT NULL,
  `created_at` datetime NOT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_chat_messages_user_id` (`user_id`),
  KEY `ix_chat_messages_created_at` (`created_at`),
  CONSTRAINT `chat_messages_ibfk_1` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- ai_usage: Consumo de IA (tokens) por usuario y función.
CREATE TABLE IF NOT EXISTS `ai_usage` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_id` int DEFAULT NULL,
  `feature` varchar(255) NOT NULL,
  `model` varchar(255) NOT NULL,
  `prompt_tokens` int NOT NULL,
  `completion_tokens` int NOT NULL,
  `total_tokens` int NOT NULL,
  `created_at` datetime NOT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_ai_usage_user_id` (`user_id`),
  KEY `ix_ai_usage_created_at` (`created_at`),
  CONSTRAINT `ai_usage_ibfk_1` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- notifications: Notificaciones y alertas de la campana.
CREATE TABLE IF NOT EXISTS `notifications` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_id` int NOT NULL,
  `title` varchar(255) NOT NULL,
  `body` text,
  `link` varchar(255) NOT NULL,
  `is_read` tinyint(1) NOT NULL,
  `created_at` datetime NOT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_notifications_created_at` (`created_at`),
  KEY `ix_notifications_is_read` (`is_read`),
  KEY `ix_notifications_user_id` (`user_id`),
  CONSTRAINT `notifications_ibfk_1` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- calendar_events: Eventos del calendario (borrado lógico).
CREATE TABLE IF NOT EXISTS `calendar_events` (
  `id` int NOT NULL AUTO_INCREMENT,
  `event_date` date NOT NULL,
  `event_time` time DEFAULT NULL,
  `category` enum('diaria','semanal','mensual','cierre','recordatorio','matricula') CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(255) NOT NULL,
  `description` text,
  `created_by` int DEFAULT NULL,
  `created_at` datetime NOT NULL,
  `deleted_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `created_by` (`created_by`),
  KEY `ix_calendar_events_event_date` (`event_date`),
  CONSTRAINT `calendar_events_ibfk_1` FOREIGN KEY (`created_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- kb_documents: Documentos de la base de conocimiento (borrado lógico).
CREATE TABLE IF NOT EXISTS `kb_documents` (
  `id` int NOT NULL AUTO_INCREMENT,
  `title` varchar(255) NOT NULL,
  `source_filename` varchar(255) NOT NULL,
  `version` varchar(255) NOT NULL,
  `is_active` tinyint(1) NOT NULL,
  `updated_by` int DEFAULT NULL,
  `updated_at` datetime NOT NULL,
  `deleted_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `updated_by` (`updated_by`),
  CONSTRAINT `kb_documents_ibfk_1` FOREIGN KEY (`updated_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- kb_chunks: Fragmentos indexados y su huella de búsqueda (embedding y modelo).
CREATE TABLE IF NOT EXISTS `kb_chunks` (
  `id` int NOT NULL AUTO_INCREMENT,
  `document_id` int NOT NULL,
  `ordinal` int NOT NULL,
  `content` text,
  `embedding` longtext,
  `embedding_model` varchar(120) DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_kb_chunks_document_id` (`document_id`),
  CONSTRAINT `kb_chunks_ibfk_1` FOREIGN KEY (`document_id`) REFERENCES `kb_documents` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- tbl_kb_archivo: Archivo original de cada documento (reindexar y descargar).
CREATE TABLE IF NOT EXISTS `tbl_kb_archivo` (
  `arc_id` int NOT NULL AUTO_INCREMENT,
  `arc_documento` int NOT NULL COMMENT 'kb_documents.id',
  `arc_nombre` varchar(255) NOT NULL,
  `arc_tipo` varchar(120) NOT NULL DEFAULT 'application/octet-stream',
  `arc_tamano` int NOT NULL DEFAULT '0' COMMENT 'Bytes',
  `arc_contenido` longblob NOT NULL,
  `arc_creado` datetime NOT NULL,
  PRIMARY KEY (`arc_id`),
  UNIQUE KEY `uq_arc_documento` (`arc_documento`),
  CONSTRAINT `fk_arc_documento` FOREIGN KEY (`arc_documento`) REFERENCES `kb_documents` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- mail_log: Bitácora de correos enviados.
CREATE TABLE IF NOT EXISTS `mail_log` (
  `id` int NOT NULL AUTO_INCREMENT,
  `subject` varchar(255) NOT NULL,
  `recipients` text,
  `status` varchar(255) NOT NULL,
  `html_path` varchar(255) NOT NULL,
  `detail` text,
  `created_at` datetime NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
