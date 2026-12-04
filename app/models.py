"""Modelo de datos — versión reducida (solo Calendario Inteligente + Asistente IA).

Incluye: usuarios, notificaciones, historial del chat, eventos de calendario,
base de conocimiento del asistente, configuración del sistema, consumo de IA y
registro de correos. NO incluye lecciones, proceso ni tips.
"""
from datetime import datetime, date, time, timezone, timedelta
from enum import Enum, IntEnum
from typing import Optional

from sqlalchemy import Column, DateTime, LargeBinary, Text, UniqueConstraint
from sqlalchemy.dialects.mysql import LONGBLOB, LONGTEXT
from sqlmodel import SQLModel, Field


def _text(default: str = ""):
    """Campo de texto largo (TEXT en MySQL, evita el límite de 255 de VARCHAR)."""
    return Field(default=default, sa_column=Column(Text))


def _longtext(default: str = ""):
    """Texto muy largo (LONGTEXT en MySQL, hasta 4GB) — para embeddings grandes."""
    return Field(default=default, sa_column=Column(Text().with_variant(LONGTEXT(), "mysql")))


def _dt(index: bool = False):
    """Fecha/hora naive (sin zona horaria) — DATETIME de MySQL/SQLite.

    Se fuerza el tipo `sqlalchemy.DateTime` de forma explícita para que siga
    aceptando datetimes sin tzinfo en cualquier versión de SQLModel (a partir de
    ciertas versiones, SQLModel asume datetime con zona horaria por defecto).
    """
    return Field(default_factory=now, sa_column=Column(DateTime, index=index))


# Colombia (UTC-5, sin horario de verano). Se guarda en hora local como naive
# (sin tzinfo) porque MySQL DATETIME no almacena zona horaria.
_COLOMBIA = timezone(timedelta(hours=-5))


def now() -> datetime:
    """Fecha/hora local de Colombia, naive (para columnas DATETIME)."""
    return datetime.now(_COLOMBIA).replace(tzinfo=None)


def today() -> date:
    """Fecha local de Colombia."""
    return datetime.now(_COLOMBIA).date()


# --------------------------------------------------------------------------- #
# Enumeraciones
# --------------------------------------------------------------------------- #
class Role(IntEnum):
    """Ids de los roles base en tbl_rol (el id es el rango: 1 = mayor). El usuario
    guarda el id (users.rol_id, llave foránea); los roles creados toman 4, 5…"""
    superadmin = 1
    admin = 2
    colaborador = 3


class OperativeRole(str, Enum):
    facilitador = "facilitador"
    gestor = "gestor"
    ambos = "ambos"


class Theme(str, Enum):
    system = "system"
    light = "light"
    dark = "dark"


class EventCategory(str, Enum):
    diaria = "diaria"
    semanal = "semanal"
    mensual = "mensual"
    cierre = "cierre"
    recordatorio = "recordatorio"
    matricula = "matricula"


# --------------------------------------------------------------------------- #
# Usuarios
# --------------------------------------------------------------------------- #
class User(SQLModel, table=True):
    __tablename__ = "users"

    id: Optional[int] = Field(default=None, primary_key=True)
    email: str = Field(index=True, unique=True)
    full_name: str = ""
    password_hash: str = ""
    rol_id: int = Field(default=3, foreign_key="tbl_rol.rol_id", index=True)   # rol (llave foránea)
    operative_role: OperativeRole = Field(default=OperativeRole.gestor)
    theme: Theme = Field(default=Theme.system)
    avatar_path: str = ""
    is_active: bool = True
    ai_access: bool = True          # permiso de uso del asistente de IA (por usuario)
    created_at: datetime = _dt()
    last_login: Optional[datetime] = Field(default=None, sa_column=Column(DateTime))
    # Bloqueo por intentos fallidos de inicio de sesión (Configuración → Aplicación).
    login_fallidos: int = 0
    login_bloqueado_hasta: Optional[datetime] = Field(default=None, sa_column=Column(DateTime, nullable=True))
    # Última actividad (se actualiza al navegar, máx. una vez por minuto): Panel → conectados ahora.
    last_seen_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime, nullable=True))
    # Borrado lógico: con fecha = eliminado (no ingresa ni aparece en listas);
    # se conserva su historial y consumo de IA. Se restaura desde Usuarios.
    deleted_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime, nullable=True))


class Notification(SQLModel, table=True):
    __tablename__ = "notifications"

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    title: str = ""
    body: str = _text()
    link: str = ""
    is_read: bool = Field(default=False, index=True)
    created_at: datetime = _dt(index=True)


class ChatMessage(SQLModel, table=True):
    __tablename__ = "chat_messages"

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    role: str = "user"
    content: str = _text()
    sources: str = ""
    created_at: datetime = _dt(index=True)


# --------------------------------------------------------------------------- #
# Calendario inteligente
# --------------------------------------------------------------------------- #
class CalendarEvent(SQLModel, table=True):
    __tablename__ = "calendar_events"

    id: Optional[int] = Field(default=None, primary_key=True)
    event_date: date = Field(index=True)
    event_time: Optional[time] = Field(default=None)
    category: EventCategory = Field(default=EventCategory.mensual)
    title: str = ""
    description: str = _text()
    created_by: Optional[int] = Field(default=None, foreign_key="users.id")
    created_at: datetime = _dt()
    deleted_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime, nullable=True))


def eventos_vigentes():
    """Consulta base de eventos SIN los eliminados (borrado lógico). Toda lectura
    de eventos para mostrar o enviar parte de aquí."""
    from sqlmodel import select
    return select(CalendarEvent).where(CalendarEvent.deleted_at == None)  # noqa: E711


# --------------------------------------------------------------------------- #
# Base de conocimiento del asistente
# --------------------------------------------------------------------------- #
class KBDocument(SQLModel, table=True):
    __tablename__ = "kb_documents"

    id: Optional[int] = Field(default=None, primary_key=True)
    title: str = ""
    source_filename: str = ""
    version: str = "1.0"
    is_active: bool = True
    updated_by: Optional[int] = Field(default=None, foreign_key="users.id")
    updated_at: datetime = _dt()
    deleted_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime, nullable=True))


def documentos_vigentes():
    """Consulta base de documentos SIN los eliminados (borrado lógico)."""
    from sqlmodel import select
    return select(KBDocument).where(KBDocument.deleted_at == None)  # noqa: E711


class KBChunk(SQLModel, table=True):
    __tablename__ = "kb_chunks"

    id: Optional[int] = Field(default=None, primary_key=True)
    document_id: int = Field(foreign_key="kb_documents.id", index=True)
    ordinal: int = 0
    content: str = _text()
    embedding: str = _longtext()
    # Modelo con el que se calculó la huella (None = cargado antes de guardarlo).
    # Si no coincide con el configurado, hay que reindexar.
    embedding_model: Optional[str] = Field(default=None, max_length=120)


class ChatSuggestion(SQLModel, table=True):
    __tablename__ = "chat_suggestions"

    id: Optional[int] = Field(default=None, primary_key=True)
    text: str = ""
    order: int = 0
    is_active: bool = True


# --------------------------------------------------------------------------- #
# Configuración del sistema (clave/valor)
# --------------------------------------------------------------------------- #
class Setting(SQLModel, table=True):
    __tablename__ = "settings"

    key: str = Field(primary_key=True, max_length=190)
    value: str = _text()
    updated_by: Optional[int] = Field(default=None, foreign_key="users.id")
    # Descripción en lenguaje claro de para qué sirve la clave. Única fuente:
    # seeds/20261126_insert_datos_iniciales.sql.
    detail: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    updated_at: datetime = _dt()


# --------------------------------------------------------------------------- #
# Consumo de IA
# --------------------------------------------------------------------------- #
class AIUsage(SQLModel, table=True):
    __tablename__ = "ai_usage"

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: Optional[int] = Field(default=None, foreign_key="users.id", index=True)
    feature: str = "chat"
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    created_at: datetime = _dt(index=True)


# --------------------------------------------------------------------------- #
# Auditoría / mailings
# --------------------------------------------------------------------------- #
class MailLog(SQLModel, table=True):
    __tablename__ = "mail_log"

    id: Optional[int] = Field(default=None, primary_key=True)
    subject: str = ""
    recipients: str = _text()   # TEXT: con VARCHAR(255) la lista se truncaba (o fallaba en modo estricto)
    status: str = "mockup"
    html_path: str = ""
    detail: str = _text()
    created_at: datetime = _dt()


class Rol(SQLModel, table=True):
    """Roles. El rango lo da rol_id: 1 = Superadministrador (mayor rango); quien
    tiene el rol N gestiona usuarios y roles con id >= N. Ver app/permisos.py."""
    __tablename__ = "tbl_rol"

    rol_id: Optional[int] = Field(default=None, primary_key=True)
    rol_nombre: str = Field(max_length=80, unique=True)
    rol_creado: datetime = _dt()


class RolPermiso(SQLModel, table=True):
    """Permiso de un rol sobre un módulo del menú: ver, crear, editar o eliminar."""
    __tablename__ = "tbl_rol_permiso"
    __table_args__ = (UniqueConstraint("rol_id", "rpe_modulo", "rpe_accion", name="uq_rpe_rol_modulo_accion"),)

    rpe_id: Optional[int] = Field(default=None, primary_key=True)
    rol_id: int = Field(foreign_key="tbl_rol.rol_id", index=True)
    rpe_modulo: str = Field(max_length=40)
    rpe_accion: str = Field(max_length=20)


class Ejecucion(SQLModel, table=True):
    """Una fila por tarea programada y día: quien la inserta primero la ejecuta
    (evita el correo diario duplicado con varias réplicas o reinicios)."""
    __tablename__ = "tbl_ejecucion"
    __table_args__ = (UniqueConstraint("eje_tarea", "eje_fecha", name="uq_eje_tarea_fecha"),)

    eje_id: Optional[int] = Field(default=None, primary_key=True)
    eje_tarea: str = Field(max_length=60)
    eje_fecha: date
    eje_instancia: str = Field(default="", max_length=120)
    eje_creado: datetime = _dt()


class AuditoriaConfig(SQLModel, table=True):
    """Historial de cambios de `settings` (ver app/auditoria.py)."""
    __tablename__ = "tbl_auditoria_config"

    aud_id: Optional[int] = Field(default=None, primary_key=True)
    aud_clave: str = Field(max_length=80, index=True)
    aud_anterior: Optional[str] = Field(default=None, sa_column=Column(Text().with_variant(LONGTEXT(), "mysql"), nullable=True))
    aud_nuevo: Optional[str] = Field(default=None, sa_column=Column(Text().with_variant(LONGTEXT(), "mysql"), nullable=True))
    aud_usuario_id: Optional[int] = Field(default=None, foreign_key="users.id")
    aud_origen: str = Field(max_length=20)
    aud_fecha: datetime = _dt(index=True)


class KBArchivo(SQLModel, table=True):
    """Archivo original de un documento de la base de conocimiento: permite
    reindexar desde el archivo real (enlaces incluidos) y descargarlo."""
    __tablename__ = "tbl_kb_archivo"

    arc_id: Optional[int] = Field(default=None, primary_key=True)
    arc_documento: int = Field(foreign_key="kb_documents.id", unique=True)
    arc_nombre: str = Field(max_length=255)
    arc_tipo: str = Field(default="application/octet-stream", max_length=120)
    arc_tamano: int = 0
    arc_contenido: bytes = Field(sa_column=Column(LargeBinary().with_variant(LONGBLOB(), "mysql"), nullable=False))
    arc_creado: datetime = _dt()


class SesionUsuario(SQLModel, table=True):
    """Sesión de inicio real, del lado del servidor (tarea 1962). La cookie solo
    guarda un identificador aleatorio; aquí se guarda su huella SHA-256. Cerrar
    sesión, la inactividad o cerrar todas las pestañas la marcan como cerrada y
    esa cookie deja de servir aunque alguien la copie (ver app/sesiones.py)."""
    __tablename__ = "tbl_sesion"

    ses_id: str = Field(primary_key=True, max_length=64)
    ses_usuario_id: int = Field(foreign_key="users.id", index=True)
    ses_creada_at: datetime = _dt()
    ses_actividad_at: datetime = _dt()
    ses_pulso_at: datetime = _dt()
    ses_cierre_pendiente_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime, nullable=True))
    ses_cerrada_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime, nullable=True, index=True))
    ses_motivo: Optional[str] = Field(default=None, max_length=30)
    ses_ip: str = Field(default="", max_length=45)
    ses_agente: str = Field(default="", max_length=200)
