# Correo SMTP

Servicio de envío de correos (`app/services/mailer.py` y `app/services/smtp_providers.py`). Lo usan el mailing manual y el diario del calendario.


## Configuración → Correo (SMTP) (desde el 25/11/2026)

Todo lo necesario para que el correo funcione queda **guardado en la base** (antes, con un proveedor de la lista, servidor/puerto/cifrado no se guardaban: se deducían al enviar).

| Bloque | Campo | Setting |
|---|---|---|
| Servidor | Plantilla (Gmail, Outlook, Titan, Zoho…): **solo rellena** servidor, puerto y seguridad en pantalla | `smtp_provider` |
| | Servidor SMTP (obligatorio para enviar) | `smtp_host` |
| | Puerto (587 o 465) | `smtp_port` |
| | Seguridad: STARTTLS · SSL/TLS · sin cifrado | `smtp_security` |
| Cuenta | Usuario (correo con el que inicia sesión) | `smtp_user` |
| | Contraseña (en Gmail/Outlook, contraseña de aplicación). Vacía = conservar la guardada; si cambian servidor o usuario, se exige | `smtp_password` |
| Remitente | Nombre visible (ej. "Intranet XM ISA") | `smtp_from_name` |
| | Correo remitente (vacío = el usuario; debe ser la misma cuenta o un alias autorizado) | `smtp_from` |
| | Responder a (opcional) | `smtp_reply_to` |

- **Guardar correo** valida: servidor presente si hay usuario, puerto 1-65535, correos bien escritos.
- **Probar conexión** inicia sesión en el servidor con lo guardado **sin enviar correos** y dice el resultado en lenguaje claro (`MAIL-017` correcto / `MAIL-018` fallido en Logs).
- Al enviar se usa lo guardado; si el puerto principal no responde se intenta el alterno (587 STARTTLS ↔ 465 SSL). Si `smtp_host` estuviera vacío (configuración anterior), se deduce del proveedor como antes.


### Cambio de proveedor

La cuenta, la contraseña y el remitente pertenecen al proveedor. Al elegir otro proveedor en la plantilla:

- En pantalla se **vacían** Usuario, Contraseña, Correo remitente y "Responder a", y se muestra *"Cambiaste de proveedor: escribe la cuenta, la contraseña y el remitente del nuevo proveedor"*. El **Nombre visible** se conserva. Si se vuelve al proveedor guardado, se restauran los datos.
- El servidor exige lo mismo (también por Postman): si cambió el proveedor o el servidor, no guarda si el usuario es el anterior, si el remitente es el anterior o si falta la contraseña.

## Configuración

En la tabla `settings`, **siempre desde Configuración → Correo (SMTP)** (`/admin/configuracion`, permiso `admin_correo`: ver = solo lectura, editar = guardar y probar). Al guardar, cada valor se valida y se aplica de inmediato, sin reiniciar. Todo lo que se ve en la card **se guarda** tal cual; la plantilla solo rellena campos en pantalla.

| Clave | Valor inicial (migración) | Uso |
|---|---|---|
| `smtp_provider` | `titan` | Plantilla elegida (`custom` = Personalizado, o gmail, outlook, titan, zoho, sendgrid…). Solo sirve para rellenar la pantalla y como respaldo si `smtp_host` está vacío |
| `smtp_host` | según proveedor (`seeds/20261126_insert_datos_iniciales.sql`) | Servidor SMTP; obligatorio si hay usuario |
| `smtp_port` | según proveedor | Puerto 1-65535 (normalmente 587 o 465) |
| `smtp_security` | según proveedor | `starttls` · `ssl` · `plain` (sin cifrado, no recomendado) |
| `smtp_user` | vacío | Usuario de autenticación (en QA/PRO: la cuenta de notificaciones XM ISA) |
| `smtp_password` | vacío | Contraseña; vacía al guardar = conservar la guardada |
| `smtp_from` | vacío | Correo remitente (vacío = usuario) |
| `smtp_from_name` | nombre de la app | Nombre visible del remitente |
| `smtp_reply_to` | vacío | Dirección "Responder a" (opcional) |


Valores iniciales de el seed `seeds/20261126_insert_datos_iniciales.sql`.

Plantillas predefinidas (`app/services/smtp_providers.py`, única fuente para la pantalla y el respaldo):

| Proveedor | Servidor | Puerto · cifrado |
|---|---|---|
| Gmail | `smtp.gmail.com` | 587 · STARTTLS |
| Outlook / Office365 | `smtp.office365.com` | 587 · STARTTLS |
| Titan Email (QA/PRO) | `smtp.titan.email` | 465 · SSL |
| Zoho · Yahoo | `smtp.zoho.com` · `smtp.mail.yahoo.com` | 465 · SSL |
| Brevo · SendGrid · Mailgun · Amazon SES · iCloud | Ver el archivo | 587 · STARTTLS |

Si el primero falla, se prueba la alternativa 465 ↔ 587 (salvo con `plain`).

### Al cambiar de plantilla o de cuenta

- Elegir una plantilla rellena servidor, puerto y seguridad; se pueden ajustar antes de guardar. **Personalizado** no rellena nada.
- Al cambiar la seguridad, el puerto típico la acompaña (SSL/TLS → 465, STARTTLS → 587).
- Si cambian el servidor o el usuario y ya había una contraseña guardada, se **exige** la de la nueva cuenta (también lo valida el servidor).

## Envío

`send_email(session, subject, recipients, html, attachments)`:

1. Toma servidor, puerto y seguridad guardados (`mailer.candidatos()`), con alternativa 465 ↔ 587; si `smtp_host` está vacío (configuración anterior), los deduce del proveedor o del dominio (`resolve_candidates`).
2. Si no hay servidor posible o falta usuario/contraseña → no envía y registra un **mockup** en `mail_log` con el motivo.
3. Prueba cada candidato hasta que uno funcione → `mail_log.status = sent`.
4. Si todos fallan → `mail_log.status = error` con el detalle de cada intento (se ve en Admin → Calendario).

Mensaje MIME HTML con adjuntos opcionales.

**Privacidad (copia oculta, 24/11/2026):** con varios destinatarios, el encabezado `Para` muestra solo el remitente y la lista real va únicamente en el sobre SMTP. Así nadie ve los correos de los demás; no se agrega encabezado `Bcc`. Con un solo destinatario, `Para` es ese destinatario. Aplica al correo diario y al envío manual. La lista completa queda en `mail_log` para auditoría.

Cada envío también queda en el log diario (`MAIL-001` enviado, `MAIL-002` mockup, `MAIL-003` error) con el asunto y el número de destinatarios, sin sus correos ([Registro-de-eventos.md](Registro-de-eventos.md)).

## En local

Con el SMTP vacío (valor inicial, y también en la copia de QA, donde se vacía al importarla) los correos quedan como **mockup** en `mail_log` y no sale nada a usuarios reales. En Admin → Calendario → "Últimos envíos" se ven como *Mockup* con el detalle "Falta usuario o contraseña SMTP".

### Probar envíos reales con Gmail

1. **En la cuenta de Google** (una vez):
   - Activar la verificación en 2 pasos: https://myaccount.google.com/security
   - Crear una **contraseña de aplicación** en https://myaccount.google.com/apppasswords (nombre, por ejemplo, "Intranet local"). Son 16 letras: copiarlas **sin espacios**.
   - Gmail no acepta la contraseña normal de la cuenta por SMTP.
2. **En la app**, Configuración → Correo (SMTP):

   | Campo | Valor |
   |---|---|
   | Plantilla | Gmail (rellena `smtp.gmail.com`, 587, STARTTLS) |
   | Usuario | La cuenta completa (`tucuenta@gmail.com`) |
   | Contraseña | La contraseña de aplicación |
   | Remitente | La misma cuenta, o vacío |
   | Entorno | Local (no cambiarlo) |

   Guardar.
3. **Enviar solo a correos propios:** Calendario y mailing → "Enviar ahora", marcando uno por uno los usuarios de prueba con correos propios. No usar "Todos": en la copia de QA hay correos reales del cliente.
4. **Verificar:** en "Últimos envíos" debe quedar **Enviado** con el detalle "Enviado vía smtp.gmail.com…", y el correo debe llegar (revisar también Spam). Si queda **Error**, el detalle dice por qué; lo más común es una contraseña de aplicación mal copiada o la verificación en 2 pasos desactivada.
5. **Al terminar:** revocar la contraseña de aplicación en la misma página de Google si ya no se usará (queda en texto plano en `settings` de la base local).

### Consultar el registro desde la base

```sql
SELECT id, created_at, status, subject, detail
FROM mail_log ORDER BY id DESC LIMIT 10;
```

`status`: `sent` (salió), `mockup` (no se intentó: falta configuración), `error` (se intentó y falló; `detail` tiene cada intento).

## Observaciones

- La contraseña SMTP se guarda en texto plano en `settings`.
- No hay cola ni reintentos diferidos: si el SMTP falla, el correo queda en `error` y no se reenvía.
