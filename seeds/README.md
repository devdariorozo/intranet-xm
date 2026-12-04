# Seeds: datos base del sistema

Los datos con que la intranet **arranca y se puede ingresar** a configurar lo demás. Son los **mismos en todos los ambientes** (local, QA y PRO) y se aplican después de la estructura de [`../migraciones/`](../migraciones/README.md), con el mismo comando:

```bash
uv run --no-project --env-file .env -- python -m app.migrate      # migraciones/ y luego seeds/
```

En local la app los aplica sola al arrancar; en QA/PRO van en el paquete que ejecuta Base de Datos antes del despliegue. Cada archivo se aplica una vez y queda registrado en `tbl_migration` como `seeds/<archivo>`.

| Archivo | Qué carga |
|---|---|
| `20261126_insert_datos_iniciales.sql` | Roles base (1 Superadministrador, 2 Administrador, 3 Colaborador) y su matriz de permisos; configuración completa de `settings` (valor inicial + descripción, prompt del asistente; SMTP, llave de IA y `secret_key` vacíos); preguntas sugeridas; y la **única cuenta inicial**: Superadministrador `superadmin@groupcosbpo.com` ("Desarrollo Montechelo"), con su contraseña solo como hash bcrypt (se solicita al coordinador de desarrollo y se cambia en Perfil tras el primer ingreso) |
| `20261126_insert_eventos_demo.sql` | 6 eventos `[DEMO]` del calendario con fechas relativas al día de carga: 2 de **hoy** (para ver el calendario y el correo diario desde el primer ingreso) y otros a 1, 3, 7 y 14 días. Se eliminan desde Calendario y mailing cuando ya no se necesiten |
| `20261204_insert_sesion_settings.sql` | Tarea 1962: `sesion_inactividad_minutos` (30) y `sesion_cerrar_con_navegador` (true) |

Reglas:

- **Los demás usuarios se crean desde la app** (Admin → Usuarios: crear o importar). La base de conocimiento se carga desde Admin → Base de conocimiento.
- **Sin secretos ni datos personales:** ninguna contraseña en texto plano (solo hash), ni llaves, ni datos del cliente.
- **Nuevo seed:** `seeds/{YYYYMMDD}_{accion}_{objeto}.sql`, idempotente (`INSERT IGNORE` o `WHERE NOT EXISTS`) y con cabecera. Una clave nueva de configuración va aquí con su `detail` y en `CATALOG` (`app/appsettings.py`).
