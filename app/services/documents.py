"""Extracción de texto de documentos (PDF, DOCX, DOC, TXT, MD).

Se usa tanto para indexar la base de conocimiento como para que el asistente
pueda leer archivos adjuntos. El objetivo es ser lo más tolerante posible con
los formatos reales que suben los usuarios.
"""
from io import BytesIO
from typing import List

# Formatos que la IA puede leer como texto. Se bloquea todo lo demás (video,
# imágenes, hojas de cálculo, audio…) porque no se pueden interpretar y solo
# consumirían tokens sin resultado útil.
# Tipos y límites: en la tabla settings (Configuración → Archivos adjuntos).


def tipos(clave: str) -> list:
    """Extensiones permitidas según settings (asistente_adjunto_tipos,
    kb_archivo_tipos, mailing_adjuntos_tipos)."""
    from .. import appsettings
    return appsettings.get_exts(clave)


def etiqueta(exts) -> str:
    """Lista legible de tipos: ".pdf, .docx, .txt"."""
    return ", ".join(exts)


def max_bytes(clave_mb: str) -> int:
    from .. import appsettings
    return appsettings.get_int(clave_mb) * 1024 * 1024


def firma_valida(filename: str, raw: bytes) -> bool:
    """El contenido corresponde a la extensión (un .pdf renombrado que no es PDF
    se rechaza antes de procesarlo)."""
    name = (filename or "").lower()
    if name.endswith(".pdf"):
        return raw[:5] == b"%PDF-"
    if name.endswith(".docx"):
        return raw[:2] == b"PK"
    if name.endswith(".doc"):
        return raw[:8] == bytes.fromhex("D0CF11E0A1B11AE1")
    if name.endswith((".txt", ".md")):
        try:
            raw[:65536].decode("utf-8")
            return b"\x00" not in raw[:65536]
        except UnicodeDecodeError:
            return False
    return False


def is_allowed(filename: str, clave: str = "kb_archivo_tipos") -> bool:
    """True si el archivo tiene una extensión de documento de texto soportada."""
    return (filename or "").lower().endswith(tuple(tipos(clave)))


def extract_pdf(raw: bytes) -> str:
    """Extrae el texto de un PDF. Prueba varios motores para cubrir PDFs que
    pypdf no puede leer (texto incrustado raro, tablas, etc.)."""
    parts: List[str] = []
    todas_urls: List[str] = []
    # Motor 1: pypdf (rápido, amplia cobertura)
    try:
        from pypdf import PdfReader
        reader = PdfReader(BytesIO(raw))
        paginas = []
        for page in reader.pages:
            t = page.extract_text() or ""
            # Hipervínculos del PDF (anotaciones /Link → /URI): se agregan al final
            # de su página para que el asistente pueda devolverlos.
            urls = []
            for annot in (page.get("/Annots") or []):
                try:
                    a = annot.get_object().get("/A") or {}
                    uri = a.get("/URI")
                    if uri and str(uri) not in urls:
                        urls.append(str(uri))
                except Exception:  # noqa: BLE001
                    continue
            if urls:
                t += "\nEnlaces: " + " · ".join(urls)
                todas_urls.extend(u for u in urls if u not in todas_urls)
            paginas.append(t)
        text = "\n".join(paginas)
        if text.strip():
            parts.append(text)
    except Exception:
        pass

    # Motor 2: pdfminer.six si está disponible (más robusto en layouts complejos)
    try:
        from pdfminer.high_level import extract_text as _pdfminer_extract
        text = _pdfminer_extract(BytesIO(raw))
        if text.strip():
            parts.append(text)
    except Exception:
        pass

    # Motor 3: PyMuPDF (fitz), el más tolerante con PDFs dañados o escaneados con OCR
    try:
        import fitz  # PyMuPDF
        with fitz.open(stream=raw, filetype="pdf") as doc:
            text = "\n".join(page.get_text() for page in doc)
        if text.strip():
            parts.append(text)
    except Exception:
        pass

    # Quedarse con el resultado más largo (normalmente el más completo)
    if parts:
        mejor = max(parts, key=len)
        faltan = [u for u in todas_urls if u not in mejor]
        if faltan:   # el motor ganador no trae los enlaces: se agregan siempre
            mejor += "\n\nEnlaces del documento: " + " · ".join(faltan)
        return mejor

    # Ningún motor extrajo texto (p. ej. PDF escaneado sin OCR). No devolver los
    # bytes crudos: serían basura binaria que ensuciaría el índice/contexto.
    return ""


def extract_docx(raw: bytes) -> str:
    """Extrae texto de .docx. Incluye párrafos, celdas de tabla y además las
    URLs de los hipervínculos (incluso cuando el texto visible es "aquí" o
    similar): se añaden entre paréntesis junto al texto del enlace, para que
    el asistente las pueda devolver al usuario."""
    parts: List[str] = []
    try:
        import docx
        from docx.oxml.ns import qn
        d = docx.Document(BytesIO(raw))

        # Mapa: id de relación -> URL (los hipervínculos externos viven aquí)
        rels = {}
        try:
            for rid, rel in d.part.rels.items():
                if rel.reltype.endswith("/hyperlink") and rel.is_external:
                    rels[rid] = rel.target_ref
        except Exception:
            rels = {}

        def _para_text(p):
            """Texto del párrafo + inserción de URLs de los hipervínculos."""
            out = []
            # Recorrer los nodos del XML (párrafos pueden tener <w:hyperlink>
            # entre runs; python-docx concatena solo los runs y pierde la URL).
            for node in p._p.iter():
                tag = node.tag
                if tag == qn("w:hyperlink"):
                    # Texto visible dentro del hipervínculo
                    hlink_text = "".join(t.text or "" for t in node.iter(qn("w:t")))
                    rid = node.get(qn("r:id"))
                    url = rels.get(rid, "")
                    if url and url not in hlink_text:
                        out.append(f"{hlink_text} ({url})")
                    else:
                        out.append(hlink_text)
            # Si no procesamos hipervínculos con éxito, caer al texto plano del párrafo
            if not out:
                return p.text
            # Combinar: texto base del párrafo + urls detectadas que no estén ya
            base = p.text or ""
            extras = [h for h in out if h and h not in base]
            if extras:
                return (base + " " + " ".join(extras)).strip()
            return base

        for p in d.paragraphs:
            parts.append(_para_text(p))
        # Tablas del documento (a veces el contenido vive ahí)
        for t in d.tables:
            for row in t.rows:
                row_bits = []
                for cell in row.cells:
                    cell_bits = [_para_text(p) for p in cell.paragraphs]
                    row_bits.append(" ".join(x for x in cell_bits if x))
                parts.append(" | ".join(row_bits))
    except Exception:
        pass
    return "\n".join(p for p in parts if p and p.strip())


def extract_doc(raw: bytes) -> str:
    """Word antiguo (.doc). Intento básico: extraer tramos de texto legible."""
    try:
        import subprocess
        import tempfile
        import os
        # antiword es lo más simple si está instalado (no en Windows normalmente)
        with tempfile.NamedTemporaryFile(suffix=".doc", delete=False) as f:
            f.write(raw)
            tmp = f.name
        try:
            out = subprocess.run(["antiword", tmp], capture_output=True, text=True, timeout=20)
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    except Exception:
        pass

    # Fallback: el .doc moderno suele ser en realidad un .docx (OLE vs ZIP)
    if raw[:2] == b"PK":
        return extract_docx(raw)
    # Extracción cruda de cadenas UTF-16 (formato Word binario)
    try:
        text = raw.decode("utf-16-le", errors="ignore")
        return "".join(ch for ch in text if ch.isprintable() or ch in "\n\t")
    except Exception:
        return ""


def extract_text(filename: str, raw: bytes) -> str:
    """Detecta el formato por extensión y devuelve el texto extraído."""
    name = (filename or "").lower()
    try:
        if name.endswith(".pdf"):
            text = extract_pdf(raw)
            if text.strip():
                return text
        elif name.endswith(".docx"):
            text = extract_docx(raw)
            if text.strip():
                return text
        elif name.endswith(".doc"):
            text = extract_doc(raw)
            if text.strip():
                return text
    except Exception:
        pass

    # Formatos binarios (PDF/Word) que no dieron texto: NO decodificar los bytes
    # crudos como texto (latin-1 nunca falla y devolvería basura binaria). Se
    # devuelve vacío para que la app avise "no se pudo leer" en vez de indexar ruido.
    if name.endswith((".pdf", ".docx", ".doc")):
        return ""

    # txt / md / csv / fallback plano (solo para formatos de texto)
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return ""
