/* Protección CSRF: agrega el token de la sesión (meta csrf-token) a todos los
   formularios POST y a las peticiones fetch del mismo sitio. El servidor
   rechaza (403) cualquier envío sin él. Ver app/csrf.py. */
(function () {
  var meta = document.querySelector('meta[name="csrf-token"]');
  var tk = meta ? meta.getAttribute("content") : "";
  if (!tk) return;
  function sellar(form) {
    if ((form.getAttribute("method") || "").toLowerCase() !== "post") return;
    if (form.querySelector('input[name="csrf_token"]')) return;
    var i = document.createElement("input");
    i.type = "hidden"; i.name = "csrf_token"; i.value = tk;
    form.appendChild(i);
  }
  function sellarTodo() { document.querySelectorAll("form").forEach(sellar); }
  // Para formularios creados y enviados por código con form.submit(): ese método
  // NO dispara el evento "submit", así que deben sellarse antes de enviarse.
  window.sellarCSRF = sellar;
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", sellarTodo); else sellarTodo();
  document.addEventListener("submit", function (e) { sellar(e.target); }, true);
  var original = window.fetch;
  window.fetch = function (url, opts) {
    opts = opts || {};
    var m = (opts.method || "GET").toUpperCase();
    var mismo = typeof url === "string" ? (url.charAt(0) === "/" || url.indexOf(location.origin) === 0) : true;
    if (m !== "GET" && m !== "HEAD" && mismo) {
      var h = new Headers(opts.headers || {});
      if (!h.has("X-CSRF-Token")) h.set("X-CSRF-Token", tk);
      opts.headers = h;
    }
    return original.call(this, url, opts);
  };
})();

/* Formato de números colombiano, igual al del servidor: miles con punto y
   decimales con coma (200000 -> "200.000"; 0.3 con 2 decimales -> "0,30"). */
window.fmtNum = function (n, dec) {
  dec = dec || 0;
  var partes = Math.abs(Number(n) || 0).toFixed(dec).split(".");
  var ent = partes[0].replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return (Number(n) < 0 ? "-" : "") + ent + (dec ? "," + partes[1] : "");
};

/* Interacciones ligeras sin dependencias externas. */

// --- Overlay de carga (spinner + barra de progreso) ---
function showLoading(title, message) {
  hideLoading();
  var backdrop = document.createElement("div");
  backdrop.className = "loading-backdrop";
  backdrop.id = "loading-overlay";
  backdrop.setAttribute("role", "status");
  backdrop.setAttribute("aria-live", "polite");

  var dialog = document.createElement("div");
  dialog.className = "loading-dialog";

  var spinner = document.createElement("div");
  spinner.className = "spinner";

  var t = document.createElement("div");
  t.className = "loading-title";
  t.textContent = title || "Procesando…";

  var m = document.createElement("div");
  m.className = "loading-msg";
  m.textContent = message || "Esto puede tomar unos segundos.";

  var bar = document.createElement("div");
  bar.className = "loading-bar";
  var span = document.createElement("span");
  bar.appendChild(span);

  dialog.appendChild(spinner);
  dialog.appendChild(t);
  dialog.appendChild(m);
  dialog.appendChild(bar);
  backdrop.appendChild(dialog);
  document.body.appendChild(backdrop);
}

function hideLoading() {
  var el = document.getElementById("loading-overlay");
  if (el) el.remove();
}


// --- Notificaciones centradas (ventana de confirmación con animación) ---
function showToast(message, kind) {
  kind = kind || "ok";
  var meta = {
    ok: { icon: "\u2713", title: "¡Listo!" },
    err: { icon: "!", title: "Atención" },
    warn: { icon: "i", title: "Aviso" },
    info: { icon: "i", title: "Aviso" }
  }[kind] || { icon: "i", title: "Aviso" };

  var backdrop = document.createElement("div");
  backdrop.className = "notify-backdrop";
  backdrop.setAttribute("role", "alertdialog");
  backdrop.setAttribute("aria-modal", "true");

  var dialog = document.createElement("div");
  dialog.className = "notify-dialog";

  var icon = document.createElement("div");
  icon.className = "notify-icon " + (kind === "err" ? "err" : (kind === "ok" ? "ok" : "info"));
  icon.textContent = meta.icon;

  var title = document.createElement("div");
  title.className = "notify-title";
  title.textContent = meta.title;

  var msg = document.createElement("div");
  msg.className = "notify-msg";
  msg.textContent = message;

  var btn = document.createElement("button");
  btn.className = "btn primary";
  btn.type = "button";
  btn.textContent = "Aceptar";

  dialog.appendChild(icon);
  dialog.appendChild(title);
  dialog.appendChild(msg);
  dialog.appendChild(btn);
  backdrop.appendChild(dialog);
  document.body.appendChild(backdrop);

  var timer = null;
  function close() {
    clearTimeout(timer);
    backdrop.classList.add("closing");
    dialog.classList.add("closing");
    setTimeout(function () { backdrop.remove(); }, 200);
  }
  btn.addEventListener("click", close);
  backdrop.addEventListener("click", function (e) { if (e.target === backdrop) close(); });
  var onKey = function (e) { if (e.key === "Escape") { close(); document.removeEventListener("keydown", onKey); } };
  document.addEventListener("keydown", onKey);
  timer = setTimeout(close, 4500);
}

// --- Confirmación centrada (Cancelar / Aceptar) con animación ---
function showConfirm(message, okLabel, onConfirm, danger) {
  var backdrop = document.createElement("div");
  backdrop.className = "notify-backdrop";
  backdrop.setAttribute("role", "alertdialog");
  backdrop.setAttribute("aria-modal", "true");

  var dialog = document.createElement("div");
  dialog.className = "notify-dialog";

  var icon = document.createElement("div");
  icon.className = "notify-icon " + (danger ? "err" : "info");
  icon.textContent = danger ? "!" : "?";

  var title = document.createElement("div");
  title.className = "notify-title";
  title.textContent = "Confirmar acción";

  var msg = document.createElement("div");
  msg.className = "notify-msg";
  msg.textContent = message;

  var actions = document.createElement("div");
  actions.className = "notify-actions";

  var cancel = document.createElement("button");
  cancel.className = "btn";
  cancel.type = "button";
  cancel.textContent = "Cancelar";

  var ok = document.createElement("button");
  ok.className = "btn " + (danger ? "danger-fill" : "primary");
  ok.type = "button";
  ok.textContent = okLabel || "Aceptar";

  actions.appendChild(cancel);
  actions.appendChild(ok);
  dialog.appendChild(icon);
  dialog.appendChild(title);
  dialog.appendChild(msg);
  dialog.appendChild(actions);
  backdrop.appendChild(dialog);
  document.body.appendChild(backdrop);

  var onKey = function (e) { if (e.key === "Escape") close(false); };
  function close(result) {
    document.removeEventListener("keydown", onKey);
    backdrop.classList.add("closing");
    dialog.classList.add("closing");
    setTimeout(function () { backdrop.remove(); }, 200);
    if (result && typeof onConfirm === "function") onConfirm();
  }
  cancel.addEventListener("click", function () { close(false); });
  ok.addEventListener("click", function () { close(true); });
  backdrop.addEventListener("click", function (e) { if (e.target === backdrop) close(false); });
  document.addEventListener("keydown", onKey);
  cancel.focus();      // por seguridad, el foco inicial queda en Cancelar
}

/* Confirmación obligatoria en todo el sistema: cualquier formulario o botón con
   data-confirm="mensaje" abre el diálogo antes de enviar. Opcionales:
   data-confirm-ok="Texto del botón" y data-confirm-danger (botón rojo). */
document.addEventListener("submit", function (e) {
  var form = e.target;
  var btn = e.submitter;
  var src = (btn && btn.hasAttribute("data-confirm")) ? btn : (form.hasAttribute("data-confirm") ? form : null);
  if (!src || form.dataset.confirmado === "1") return;
  e.preventDefault();
  showConfirm(src.getAttribute("data-confirm"), src.getAttribute("data-confirm-ok") || "Confirmar", function () {
    form.dataset.confirmado = "1";
    if (form.requestSubmit) form.requestSubmit(btn || undefined); else form.submit();
  }, src.hasAttribute("data-confirm-danger"));
}, true);

/* Estándar del sistema: un envío a la vez. Al enviar un formulario (después de
   la confirmación, si la tiene) se desactivan sus botones y el pulsado muestra
   "Enviando…" hasta que la página responda. Un segundo clic no hace nada.
   El servidor además rechaza la misma acción repetida (app/antidoble.py).
   Excepciones: formularios que el JS maneja por su cuenta (preventDefault, p. ej.
   el chat) y los que abren otra pestaña (target) o llevan data-sin-bloqueo. */
document.addEventListener("submit", function (e) {
  if (e.defaultPrevented) return;
  var form = e.target;
  if ((form.getAttribute("method") || "get").toLowerCase() !== "post") return;   // filtros y descargas (GET): libres
  if (form.target || form.hasAttribute("data-sin-bloqueo")) return;
  if (form.dataset.enviando === "1") { e.preventDefault(); return; }
  form.dataset.enviando = "1";
  var pulsado = e.submitter;
  // Se desactiva en el siguiente ciclo: así el botón pulsado alcanza a viajar
  // en el formulario (un botón desactivado no se envía).
  setTimeout(function () {
    var botones = Array.prototype.slice.call(form.querySelectorAll('button[type="submit"], button:not([type]), input[type="submit"]'));
    if (form.id) botones = botones.concat(Array.prototype.slice.call(document.querySelectorAll('[form="' + form.id + '"]')));
    botones.forEach(function (b) {
      b.disabled = true;
      b.classList.add("is-busy");
      if (b === pulsado && b.tagName === "BUTTON") {
        b.dataset.textoOriginal = b.innerHTML;
        b.innerHTML = '<span class="btn-spin" aria-hidden="true"></span> Enviando…';
      }
    });
    form.setAttribute("aria-busy", "true");
  }, 0);
});
// Si el navegador vuelve a la página desde su caché (botón Atrás), se reactivan.
window.addEventListener("pageshow", function () {
  document.querySelectorAll("form[data-enviando]").forEach(function (form) {
    delete form.dataset.enviando;
    form.removeAttribute("aria-busy");
    form.querySelectorAll(".is-busy").forEach(function (b) {
      b.disabled = false; b.classList.remove("is-busy");
      if (b.dataset.textoOriginal) { b.innerHTML = b.dataset.textoOriginal; delete b.dataset.textoOriginal; }
    });
  });
});

document.addEventListener("DOMContentLoaded", function () {
  // Flash messages por query string
  try {
    var params = new URLSearchParams(window.location.search);
    if (params.get("ok")) showToast(params.get("ok"), "ok");
    if (params.get("err")) showToast(params.get("err"), "err");
    if (params.get("ok") || params.get("err")) {
      params.delete("ok"); params.delete("err");
      var url = window.location.pathname + (params.toString() ? "?" + params.toString() : "");
      window.history.replaceState({}, "", url);
    }
  } catch (e) {}

  // Botón copiar (delegación)
  document.addEventListener("click", function (ev) {
    var btn = ev.target.closest(".copy-btn");
    if (!btn) return;
    var target = btn.closest(".msg");
    var text = target ? target.getAttribute("data-copy") || target.innerText : "";
    if (navigator.clipboard && text) {
      navigator.clipboard.writeText(text).then(function () { showToast("Copiado", "ok"); });
    }
  });

  // Botón descargar PDF del resultado (delegación)
  document.addEventListener("click", function (ev) {
    var btn = ev.target.closest(".dl-btn");
    if (!btn) return;
    var target = btn.closest(".msg");
    var text = target ? (target.getAttribute("data-copy") || target.innerText) : "";
    if (!text) return;
    var f = document.createElement("form");
    f.method = "POST"; f.action = "/asistente/descargar"; f.target = "_blank";
    var inp = document.createElement("input");
    inp.type = "hidden"; inp.name = "text"; inp.value = text;
    f.appendChild(inp);
    if (window.sellarCSRF) window.sellarCSRF(f);   // f.submit() no dispara "submit": token aquí
    document.body.appendChild(f); f.submit();
    document.body.removeChild(f);
  });

  // Lightbox: abrir imágenes ampliables al hacer clic
  document.addEventListener("click", function (ev) {
    var img = ev.target.closest("img.zoomable");
    if (!img) return;
    openLightbox(img.getAttribute("src"), img.getAttribute("alt") || "");
  });

  // --- Chat del asistente: streaming ---
  var form = document.getElementById("chat-form");
  if (form) {
    var log = document.getElementById("chat-log");
    var input = document.getElementById("chat-input");
    var streamUrl = form.dataset.streamUrl;

    // La conversación queda pegada al final (junto a la caja de pregunta). Si el
    // usuario sube a leer algo anterior, no se le jala hacia abajo hasta que vuelva
    // al final; al enviar una pregunta siempre se baja.
    var pegado = true;
    log.addEventListener("scroll", function () {
      pegado = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
    });
    function alFinal(forzar) {
      if (forzar) pegado = true;
      if (pegado) log.scrollTop = log.scrollHeight;
    }

    var PREFIJO_RIESGO = "Mejorar riesgo: ";
    function marcarRiesgo(el) {
      var t = el.textContent;
      if (t.indexOf(PREFIJO_RIESGO) === 0) el.textContent = t.slice(PREFIJO_RIESGO.length);
      var tag = document.createElement("span");
      tag.className = "msg-tag";
      // Mismo ícono de escudo del botón "Mejorar riesgo".
      var ico = document.querySelector("#risk-btn svg");
      if (ico) tag.appendChild(ico.cloneNode(true));
      tag.appendChild(document.createTextNode("Mejorar riesgo"));
      el.insertBefore(tag, el.firstChild);
    }
    Array.prototype.forEach.call(document.querySelectorAll("#chat-log .msg.user"), function (el) {
      if (el.textContent.trim().indexOf(PREFIJO_RIESGO) === 0) { el.textContent = el.textContent.trim(); marcarRiesgo(el); }
    });

    function bubble(cls, text) {
      var el = document.createElement("div");
      el.className = "msg " + cls;
      el.textContent = text || "";
      log.appendChild(el);
      alFinal(true);
      return el;
    }

    // Render ligero de Markdown -> HTML (negritas, cursivas, listas, enlaces,
    // encabezados y código). Escapa el HTML primero para evitar inyección.
    function escapeHtml(s) {
      return (s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    }
    function mdToHtml(src) {
      var text = escapeHtml(src);
      text = text.replace(/```([\s\S]*?)```/g, function (_, c) {
        return "<pre><code>" + c.replace(/^\n/, "") + "</code></pre>";
      });
      text = text.replace(/`([^`]+)`/g, "<code>$1</code>");
      text = text.replace(/^\s*#{3,}\s+(.+)$/gm, "<h4>$1</h4>");
      text = text.replace(/^\s*##\s+(.+)$/gm, "<h3>$1</h3>");
      text = text.replace(/^\s*#\s+(.+)$/gm, "<h3>$1</h3>");
      text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
      text = text.replace(/__([^_]+)__/g, "<strong>$1</strong>");
      text = text.replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<em>$2</em>");
      text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
        '<a href="$2" target="_blank" rel="noopener">$1</a>');
      text = text.replace(/(^|\s)(https?:\/\/[^\s<]+)/g,
        '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
      var lines = text.split("\n"), out = [], i = 0;
      while (i < lines.length) {
        if (/^\s*[-*]\s+/.test(lines[i])) {
          out.push("<ul>");
          while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
            out.push("<li>" + lines[i].replace(/^\s*[-*]\s+/, "") + "</li>"); i++;
          }
          out.push("</ul>"); continue;
        }
        if (/^\s*\d+\.\s+/.test(lines[i])) {
          out.push("<ol>");
          while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
            out.push("<li>" + lines[i].replace(/^\s*\d+\.\s+/, "") + "</li>"); i++;
          }
          out.push("</ol>"); continue;
        }
        out.push(lines[i]); i++;
      }
      text = out.join("\n");
      text = text.replace(/\n{2,}/g, "<br><br>").replace(/\n/g, "<br>");
      text = text.replace(/(<\/(?:ul|ol|pre|h3|h4|li)>)<br>/g, "$1");
      text = text.replace(/<br>(<(?:ul|ol|pre|h3|h4)>)/g, "$1");
      return text;
    }

    // Renderiza el Markdown de los mensajes del historial (ya cargados en la página),
    // conservando los bloques de fuentes y el botón de copiar.
    Array.prototype.forEach.call(
      document.querySelectorAll("#chat-log .msg.bot[data-copy]"), function (el) {
        var raw = el.getAttribute("data-copy");
        if (!raw) return;
        Array.prototype.slice.call(el.childNodes).forEach(function (n) {
          if (n.nodeType === 3) el.removeChild(n);   // quita los nodos de texto crudo
        });
        var holder = document.createElement("span");
        holder.innerHTML = mdToHtml(raw);
        el.insertBefore(holder, el.firstChild);
      });
    alFinal(true);                                   // al abrir: la conversación más reciente
    window.addEventListener("load", function () { alFinal(true); });
    window.addEventListener("resize", function () { alFinal(false); });

    function addCopy(botEl, fullText) {
      botEl.setAttribute("data-copy", fullText);
      var bar = document.createElement("div");
      bar.className = "msg-actions";
      var b = document.createElement("button");
      b.className = "copy-btn btn sm";
      b.type = "button";
      b.textContent = "Copiar";
      bar.appendChild(b);
      var d = document.createElement("button");
      d.className = "dl-btn btn sm";
      d.type = "button";
      d.textContent = "Descargar PDF";
      bar.appendChild(d);
      botEl.appendChild(bar);
    }

    async function send(message, mode, file) {
      var limpiar = document.getElementById("chat-limpiar");
      if (limpiar) { limpiar.disabled = false; limpiar.title = "Borra la conversación de esta pantalla"; }
      var riesgo = mode === "risk";
      var label = (file ? "📎 " + file.name + (message ? "\n" : "") : "") + (message || "");
      var u = bubble("user", label);
      if (riesgo) marcarRiesgo(u);
      var bot = bubble("bot", "");
      // Mientras la IA escribe: animación y qué está haciendo.
      var haciendo = riesgo ? "Mejorando la redacción del riesgo (causa, evento, consecuencia)…" : "";
      bot.innerHTML = '<span class="typing" aria-label="Escribiendo"><i></i><i></i><i></i></span>' +
        (haciendo ? '<span class="espera">' + haciendo + '</span>' : "");
      // Si la IA tarda (los modelos que "razonan" pueden tomar 30-60 s antes de
      // escribir), se avisa para que no parezca detenido.
      var esperaTimer = setTimeout(function () {
        if (!acc) bot.innerHTML = '<span class="typing" aria-label="Pensando"><i></i><i></i><i></i></span>' +
          '<span class="espera">' + (haciendo ? haciendo + " " : "") + "Sigue pensando… puede tardar hasta un minuto.</span>";
      }, 8000);
      var pintado = 0;
      var acc = "";
      try {
        var data = new FormData();
        data.append("message", message || "");
        data.append("mode", mode || "ask");
        if (file) data.append("file", file);
        var res = await fetch(streamUrl, { method: "POST", body: data });
        // H2: si el servidor no responde bien (503 del ingress, sesión vencida…)
        // se muestra un mensaje claro en vez del HTML de la página de error.
        var ctype = (res.headers.get("content-type") || "").toLowerCase();
        if (!res.ok || res.redirected || ctype.indexOf("text/plain") !== 0) {
          clearTimeout(esperaTimer);
          bot.classList.remove("streaming");
          bot.textContent = chatErrorText(res);
          return;
        }
        var reader = res.body.getReader();
        var decoder = new TextDecoder();
        var sources = "";
        while (true) {
          var chunk = await reader.read();
          if (chunk.done) break;
          var textPart = decoder.decode(chunk.value, { stream: true });
          // El separador \x1f marca el bloque final de fuentes
          var sepIdx = textPart.indexOf("\x1f");
          if (sepIdx >= 0) {
            acc += textPart.slice(0, sepIdx);
            sources = textPart.slice(sepIdx + 1);
          } else {
            acc += textPart;
          }
          // Se muestra a medida que llega (con formato), como máximo cada 150 ms.
          if (acc && Date.now() - pintado > 150) {
            pintado = Date.now();
            bot.innerHTML = mdToHtml(acc);
            bot.classList.add("streaming");
          }
          alFinal(false);
        }
        clearTimeout(esperaTimer);
        bot.classList.remove("streaming");
        bot.innerHTML = mdToHtml(acc);   // render final del Markdown a HTML
        bot.classList.add("md-in");      // aparición suave de la respuesta ya formateada
        if (sources) {
          var src = document.createElement("div");
          src.className = "sources";
          src.textContent = "Fuentes: " + sources;
          bot.appendChild(src);
        }
        addCopy(bot, acc);
        alFinal(false);
      } catch (e) {
        clearTimeout(esperaTimer);
        bot.classList.remove("streaming");
        if (acc) {
          // Se cortó a mitad de la respuesta: conservar lo recibido y avisar.
          bot.innerHTML = mdToHtml(acc);
          var cut = document.createElement("div");
          cut.className = "sources";
          cut.textContent = "⚠️ La respuesta se interrumpió por un problema de conexión con el servidor. Intenta de nuevo.";
          bot.appendChild(cut);
        } else {
          bot.textContent = "No se pudo conectar con el asistente. Revisa tu conexión e intenta de nuevo en unos minutos.";
        }
        alFinal(false);
      }
    }

    function chatErrorText(res) {
      if (res.redirected || res.status === 401 || res.status === 403) {
        return "Tu sesión expiró. Recarga la página e inicia sesión de nuevo.";
      }
      if (res.status === 409) {
        return "Tu pregunta anterior todavía se está procesando. Espera la respuesta antes de enviar otra.";
      }
      if (res.status === 413) {
        return "El documento adjunto es demasiado grande. Prueba con un archivo más pequeño.";
      }
      if (res.status >= 500) {
        return "El asistente no está disponible en este momento (" + res.status + "). " +
               "Intenta de nuevo en unos minutos; si adjuntaste un documento, prueba con uno más pequeño.";
      }
      return "Ocurrió un error al consultar el asistente (" + (res.status || "sin respuesta") + "). Intenta de nuevo.";
    }

    // --- Adjunto: clip con panel para arrastrar/elegir; se valida ANTES de enviar ---
    var fileInput = document.getElementById("chat-file");
    var attachBtn = document.getElementById("attach-btn");
    var pop = document.getElementById("attach-pop");
    var dropzone = document.getElementById("dropzone");
    var attachErr = document.getElementById("attach-err");
    var chip = document.getElementById("chat-chip");
    var fileClear = document.getElementById("chat-file-clear");
    var EXT = (form.dataset.ext || "").split(",").filter(Boolean);
    var MAX = parseInt(form.dataset.max || "0", 10);
    var adjunto = null;

    function tamano(b) {
      return b >= 1048576 ? window.fmtNum(b / 1048576, 1) + " MB" : window.fmtNum(Math.max(1, Math.round(b / 1024))) + " KB";
    }
    function abrirPop(abrir) {
      if (!pop) return;
      pop.hidden = !abrir;
      attachBtn.setAttribute("aria-expanded", abrir ? "true" : "false");
      if (abrir) { if (attachErr) attachErr.hidden = true; dropzone.focus(); }
    }
    function validar(f) {
      var nombre = (f.name || "").toLowerCase();
      var ext = nombre.lastIndexOf(".") >= 0 ? nombre.slice(nombre.lastIndexOf(".")) : "";
      if (EXT.indexOf(ext) < 0) {
        return "“" + f.name + "” no es un formato permitido. Solo " + form.dataset.label + ".";
      }
      if (!f.size) return "“" + f.name + "” está vacío.";
      if (MAX && f.size > MAX) return "“" + f.name + "” pesa " + tamano(f.size) + ": el máximo es " + tamano(MAX) + ".";
      return "";
    }
    function elegir(f) {
      if (!f) return;
      var err = validar(f);
      if (fileInput) fileInput.value = "";
      if (err) {
        if (attachErr) { attachErr.textContent = err; attachErr.hidden = false; }
        if (pop && pop.hidden) abrirPop(true), (attachErr.hidden = false);
        showToast(err, "err");
        return;
      }
      adjunto = f;
      document.getElementById("chat-chip-name").textContent = f.name;
      document.getElementById("chat-chip-size").textContent = " · " + tamano(f.size);
      chip.hidden = false;
      abrirPop(false);
      if (typeof estadoBotones === "function") estadoBotones();
      input.focus();
    }
    function quitar() { adjunto = null; if (chip) chip.hidden = true; if (fileInput) fileInput.value = ""; if (typeof estadoBotones === "function") estadoBotones(); }

    if (attachBtn && pop) {
      attachBtn.addEventListener("click", function (e) { e.stopPropagation(); abrirPop(pop.hidden); });
      document.addEventListener("click", function (e) {
        if (!pop.hidden && !pop.contains(e.target) && e.target !== attachBtn) abrirPop(false);
      });
      document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !pop.hidden) { abrirPop(false); attachBtn.focus(); } });
      dropzone.addEventListener("click", function () { fileInput.click(); });
      dropzone.addEventListener("keydown", function (e) {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fileInput.click(); }
      });
    }
    if (fileInput) fileInput.addEventListener("change", function () { elegir(fileInput.files[0]); });
    if (fileClear) fileClear.addEventListener("click", quitar);

    // Arrastrar y soltar: sobre el panel o sobre todo el chat.
    var zonaChat = form.closest(".card");
    var arrastres = 0;
    function conArchivos(e) { return e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], "Files") >= 0; }
    [zonaChat, dropzone].forEach(function (z) {
      if (!z || (attachBtn && attachBtn.disabled)) return;
      z.addEventListener("dragenter", function (e) { if (!conArchivos(e)) return; e.preventDefault(); arrastres++; zonaChat.classList.add("drag-over"); });
      z.addEventListener("dragover", function (e) { if (conArchivos(e)) e.preventDefault(); });
      z.addEventListener("dragleave", function () { arrastres = Math.max(0, arrastres - 1); if (!arrastres) zonaChat.classList.remove("drag-over"); });
      z.addEventListener("drop", function (e) {
        if (!conArchivos(e)) return;
        e.preventDefault(); e.stopPropagation();
        arrastres = 0; zonaChat.classList.remove("drag-over");
        if (e.dataTransfer.files.length > 1) { showToast("Adjunta un solo documento a la vez.", "err"); return; }
        elegir(e.dataTransfer.files[0]);
      });
    });

    // Botones según lo escrito: Enviar con texto o adjunto; Mejorar riesgo con
    // más de 3 caracteres y sin adjunto. El tooltip dice por qué está apagado.
    var riskBtn = document.getElementById("risk-btn");
    var sendBtn = form.querySelector(".send-btn");
    var activo = !(input && input.disabled);
    var RIESGO_MIN = parseInt(input.dataset.riesgoMin || "3", 10);
    var RIESGO_MAX = parseInt(input.dataset.riesgoMax || "1500", 10);
    // Mismas reglas que el servidor (ai.validar_mensaje): devuelve el motivo o "".
    function motivoRiesgo(t) {
      if (adjunto) return riskBtn.dataset.tipAdjunto;
      var palabras = t.match(/[^\s\d_.,;:!?¿¡()"'«»\-]{2,}/g) || [];
      if (palabras.length < RIESGO_MIN) return riskBtn.dataset.tipOff;
      if (/\?$/.test(t)) return riskBtn.dataset.tipPregunta;
      if (t.length > RIESGO_MAX) return riskBtn.dataset.tipLargo;
      return "";
    }
    function estadoBotones() {
      var t = input.value.trim();
      if (sendBtn) sendBtn.disabled = !activo || (!t && !adjunto);
      if (riskBtn) {
        var motivo = activo ? motivoRiesgo(t) : riskBtn.dataset.tipOff;
        riskBtn.disabled = !!motivo;
        riskBtn.title = motivo || riskBtn.dataset.tipOn;
      }
    }
    input.addEventListener("input", estadoBotones);

    function enviar(mode) {
      var message = input.value.trim();
      if (mode === "risk" && motivoRiesgo(message)) { estadoBotones(); return; }
      if (!message && !adjunto) { input.focus(); return; }
      send(message, mode, adjunto);
      input.value = "";
      quitar();
    }
    form.addEventListener("submit", function (ev) { ev.preventDefault(); enviar("ask"); });
    if (riskBtn) riskBtn.addEventListener("click", function () { enviar("risk"); });
    estadoBotones();

    document.querySelectorAll(".suggestions button").forEach(function (b) {
      b.addEventListener("click", function () {
        input.value = b.textContent;
        if (typeof estadoBotones === "function") estadoBotones();
        input.focus();
      });
    });
  }
});

// --- Lightbox con zoom (visor de imágenes ampliadas) ---
function openLightbox(src, alt) {
  var overlay = document.createElement("div");
  overlay.className = "lightbox";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-label", alt || "Imagen");
  overlay.innerHTML =
    '<div class="lightbox-toolbar">' +
      '<button data-act="out" title="Alejar" aria-label="Alejar">−</button>' +
      '<button data-act="reset" title="Ajustar" aria-label="Ajustar">⤡</button>' +
      '<button data-act="in" title="Acercar" aria-label="Acercar">+</button>' +
      '<button data-act="close" class="lightbox-close" title="Cerrar" aria-label="Cerrar">×</button>' +
    '</div>' +
    '<div class="lightbox-stage">' +
      '<img src="' + src + '" alt="' + (alt || "") + '" draggable="false">' +
    '</div>' +
    '<div class="lightbox-hint">Rueda del mouse o +/− para hacer zoom · arrastra para mover</div>';

  var img = overlay.querySelector("img");
  var scale = 1, tx = 0, ty = 0;
  var MIN = 1, MAX = 6;

  function apply() {
    img.style.transform = "translate(" + tx + "px," + ty + "px) scale(" + scale + ")";
    img.style.cursor = scale > 1 ? "grab" : "zoom-in";
  }
  function setScale(next) {
    next = Math.max(MIN, Math.min(MAX, next));
    if (next === scale) return;
    scale = next;
    if (scale === 1) { tx = 0; ty = 0; }   // al volver a 1, recentra
    apply();
  }

  // Rueda del mouse: zoom
  overlay.querySelector(".lightbox-stage").addEventListener("wheel", function (e) {
    e.preventDefault();
    setScale(scale + (e.deltaY < 0 ? 0.3 : -0.3));
  }, { passive: false });

  // Doble clic: alterna entre ajustado y 2.5x
  img.addEventListener("dblclick", function () { setScale(scale > 1 ? 1 : 2.5); });

  // Clic simple en la imagen: acerca un paso (si está en 1x)
  img.addEventListener("click", function (e) { e.stopPropagation(); if (scale === 1) setScale(2); });

  // Arrastrar para desplazar cuando está ampliada
  var dragging = false, sx = 0, sy = 0;
  img.addEventListener("mousedown", function (e) {
    if (scale <= 1) return;
    dragging = true; sx = e.clientX - tx; sy = e.clientY - ty;
    img.style.cursor = "grabbing"; e.preventDefault();
  });
  window.addEventListener("mousemove", function (e) {
    if (!dragging) return;
    tx = e.clientX - sx; ty = e.clientY - sy; apply();
  });
  window.addEventListener("mouseup", function () {
    if (dragging) { dragging = false; img.style.cursor = "grab"; }
  });

  // Botones de la barra
  overlay.querySelector(".lightbox-toolbar").addEventListener("click", function (e) {
    var b = e.target.closest("button"); if (!b) return;
    var act = b.getAttribute("data-act");
    if (act === "in") setScale(scale + 0.5);
    else if (act === "out") setScale(scale - 0.5);
    else if (act === "reset") setScale(1);
    else if (act === "close") close();
  });

  function close() {
    overlay.classList.add("closing");
    document.removeEventListener("keydown", onKey);
    window.removeEventListener("mousemove", onMove);
    setTimeout(function () { overlay.remove(); }, 180);
  }
  function onMove() {}
  function onKey(e) {
    if (e.key === "Escape") close();
    else if (e.key === "+" || e.key === "=") setScale(scale + 0.5);
    else if (e.key === "-") setScale(scale - 0.5);
    else if (e.key === "0") setScale(1);
  }

  // Clic en el fondo (fuera de imagen/barra) cierra
  overlay.addEventListener("click", function (e) {
    if (e.target === overlay || e.target.classList.contains("lightbox-stage")) close();
  });
  document.addEventListener("keydown", onKey);
  document.body.appendChild(overlay);
  apply();
}


/* Contadores animados reutilizables: <span data-count="1234.5" data-decimals="2"
   data-prefix="US$" data-suffix=" COP">valor final</span>. El HTML ya trae el
   valor final (sirve sin JavaScript); aquí se anima de 0 a ese valor.
   Respeta "reducir movimiento" del sistema. */
(function () {
  function run() {
    var els = document.querySelectorAll("[data-count]");
    if (!els.length) return;
    var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    els.forEach(function (el) {
      var target = parseFloat(el.getAttribute("data-count")) || 0;
      var dec = parseInt(el.getAttribute("data-decimals") || "0", 10);
      var pre = el.getAttribute("data-prefix") || "", suf = el.getAttribute("data-suffix") || "";
      function fmt(n) { return pre + window.fmtNum(n, dec) + suf; }
      if (reduced) { el.textContent = fmt(target); return; }
      var dur = 1100, start = null;
      function step(ts) {
        if (!start) start = ts;
        var p = Math.min((ts - start) / dur, 1), eased = 1 - Math.pow(1 - p, 3);
        el.textContent = fmt(target * eased);
        if (p < 1) requestAnimationFrame(step); else el.textContent = fmt(target);
      }
      requestAnimationFrame(step);
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", run); else run();
})();
