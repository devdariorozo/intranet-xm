"""Autodetección de configuración SMTP por proveedor.

El administrador solo necesita el correo y la contraseña: el servidor, el puerto
y el modo de cifrado se deducen del proveedor (preset) o del dominio del correo.
Si el proveedor no se reconoce, se usa el `smtp_host` configurado a mano.

`security` puede ser: 'ssl' (465, cifrado implícito), 'starttls' (587) o 'plain'.
"""
from typing import List, Optional, Tuple

# clave -> (etiqueta, host, puerto, security)
PROVIDERS = {
    "gmail":    ("Gmail",             "smtp.gmail.com",        587, "starttls"),
    "outlook":  ("Outlook / Office365", "smtp.office365.com",  587, "starttls"),
    "yahoo":    ("Yahoo",             "smtp.mail.yahoo.com",   465, "ssl"),
    "icloud":   ("iCloud",            "smtp.mail.me.com",      587, "starttls"),
    "zoho":     ("Zoho",              "smtp.zoho.com",         465, "ssl"),
    "titan":    ("Titan Email",       "smtp.titan.email",      465, "ssl"),
    "brevo":    ("Brevo (Sendinblue)", "smtp-relay.brevo.com", 587, "starttls"),
    "sendgrid": ("SendGrid",          "smtp.sendgrid.net",     587, "starttls"),
    "mailgun":  ("Mailgun",           "smtp.mailgun.org",      587, "starttls"),
    "ses":      ("Amazon SES",        "email-smtp.us-east-1.amazonaws.com", 587, "starttls"),
}

# dominio del correo -> clave de proveedor (para el modo "auto")
DOMAIN_MAP = {
    "gmail.com": "gmail", "googlemail.com": "gmail",
    "outlook.com": "outlook", "hotmail.com": "outlook", "live.com": "outlook",
    "hotmail.es": "outlook", "outlook.es": "outlook", "office365.com": "outlook",
    "yahoo.com": "yahoo", "yahoo.es": "yahoo",
    "icloud.com": "icloud", "me.com": "icloud",
    "zoho.com": "zoho",
    "montechelo.net": "titan",
}


def provider_choices() -> List[Tuple[str, str]]:
    """Lista (clave, etiqueta) para poblar el <select> del panel."""
    return [("auto", "Detección automática")] + [(k, v[0]) for k, v in PROVIDERS.items()] \
           + [("custom", "Personalizado (configurar servidor a mano)")]


def domain_of(email: str) -> str:
    return email.split("@", 1)[1].lower().strip() if "@" in (email or "") else ""


def detect_provider(email: str) -> Optional[str]:
    """Deduce el proveedor a partir del dominio del correo, o None."""
    return DOMAIN_MAP.get(domain_of(email))


def _security_from(port: int, use_tls: bool) -> str:
    if port == 465:
        return "ssl"
    if use_tls:
        return "starttls"
    return "plain"


def _with_fallback(host: str, port: int, security: str) -> List[Tuple[str, int, str]]:
    """Devuelve el candidato principal y su alternativa de puerto/cifrado."""
    out = [(host, port, security)]
    if security == "ssl" or port == 465:
        out.append((host, 587, "starttls"))
    else:
        out.append((host, 465, "ssl"))
    return out


def resolve_candidates(*, provider: str, host: str, port: int, use_tls: bool,
                       email: str) -> List[Tuple[str, int, str]]:
    """Orden de intentos (host, puerto, security), deduplicado.

    Prioridad: proveedor explícito → host configurado a mano → dominio del correo.
    """
    provider = (provider or "auto").strip().lower()
    host = (host or "").strip()
    candidates: List[Tuple[str, int, str]] = []

    if provider in PROVIDERS:
        _, p_host, p_port, p_sec = PROVIDERS[provider]
        candidates += _with_fallback(p_host, p_port, p_sec)
    elif provider == "custom":
        if host:  # solo en 'custom' se respeta el servidor/puerto manual
            candidates += _with_fallback(host, port or 587, _security_from(port or 587, use_tls))
    else:  # 'auto' o vacío: deducir del dominio y, si no, usar host manual
        detected = detect_provider(email)
        if detected:
            _, d_host, d_port, d_sec = PROVIDERS[detected]
            candidates += _with_fallback(d_host, d_port, d_sec)
        if host:
            candidates += _with_fallback(host, port or 587, _security_from(port or 587, use_tls))

    # dedupe conservando orden
    seen = set()
    unique = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            unique.append(c)
    return unique
