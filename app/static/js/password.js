/* Control visual de contraseñas.
   - <input data-password>: lista de chequeo en vivo (✓/✗) con las reglas del
     servidor (window.PULSE_PASS_RULES, de app/auth.py: PASSWORD_RULES).
   - <input data-password="compacto">: una sola línea ("Cumple" o "Falta: …").
   - <input data-password-confirm="id-del-campo">: debe coincidir con ese campo.
   - Botón mostrar/ocultar en cada campo y envío bloqueado mientras no cumpla.
   El servidor valida igual: esto solo guía a la persona. */
(function () {
  var REGLAS = (window.PULSE_PASS_RULES || []).map(function (r) {
    return { id: r.id, texto: r.texto, re: new RegExp(r.patron, "u") };
  });
  if (!REGLAS.length) return;

  function faltantes(v) { return REGLAS.filter(function (r) { return !r.re.test(v || ""); }); }

  function toggle(input) {
    var b = document.createElement("button");
    b.type = "button";
    b.className = "pass-eye";
    b.setAttribute("aria-label", "Mostrar contraseña");
    b.setAttribute("aria-pressed", "false");
    b.textContent = "Mostrar";
    b.addEventListener("click", function () {
      var ver = input.type === "password";
      input.type = ver ? "text" : "password";
      b.textContent = ver ? "Ocultar" : "Mostrar";
      b.setAttribute("aria-pressed", ver ? "true" : "false");
      b.setAttribute("aria-label", ver ? "Ocultar contraseña" : "Mostrar contraseña");
    });
    var wrap = document.createElement("div");
    wrap.className = "pass-wrap";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    wrap.appendChild(b);
    return wrap;
  }

  // Barra de progreso (un tramo por regla) + una sola línea con lo que falta.
  // Ocupa poco espacio; el detalle completo queda para lectores de pantalla.
  function lista(input, wrap) {
    var box = document.createElement("div");
    box.className = "pass-meter";
    box.id = (input.id || input.name) + "-reglas";
    input.setAttribute("aria-describedby", box.id);
    var barra = document.createElement("div");
    barra.className = "pass-bar";
    barra.setAttribute("role", "progressbar");
    barra.setAttribute("aria-valuemin", "0");
    barra.setAttribute("aria-valuemax", String(REGLAS.length));
    REGLAS.forEach(function () { barra.appendChild(document.createElement("span")); });
    var txt = document.createElement("div");
    txt.className = "pass-msg";
    txt.setAttribute("aria-live", "polite");
    box.appendChild(barra); box.appendChild(txt);
    wrap.insertAdjacentElement("afterend", box);
    return function () {
      var f = faltantes(input.value), hechas = REGLAS.length - f.length;
      var nivel = !input.value ? "" : (hechas <= 2 ? "bajo" : hechas < REGLAS.length ? "medio" : "ok");
      box.className = "pass-meter " + nivel;
      Array.prototype.forEach.call(barra.children, function (seg, i) { seg.classList.toggle("on", i < hechas && !!input.value); });
      barra.setAttribute("aria-valuenow", String(input.value ? hechas : 0));
      barra.setAttribute("aria-valuetext", f.length ? "Falta: " + f.map(function (r) { return r.texto; }).join(", ") : "Cumple todas las reglas");
      txt.textContent = !input.value ? "Mínimo 8 caracteres con mayúscula, minúscula, número y carácter especial."
        : (f.length ? "Falta: " + f.map(function (r) { return r.texto.toLowerCase(); }).join(", ") : "✓ Contraseña válida");
      return f.length === 0;
    };
  }

  function compacto(input, wrap) {
    var p = document.createElement("span");
    p.className = "pass-short";
    p.setAttribute("aria-live", "polite");
    wrap.insertAdjacentElement("afterend", p);
    return function () {
      var f = faltantes(input.value);
      p.classList.toggle("ok", !f.length);
      p.textContent = !input.value ? "" : (f.length ? "Falta: " + f.map(function (r) { return r.texto.toLowerCase(); }).join(", ") : "✓ Cumple");
      return f.length === 0;
    };
  }

  document.querySelectorAll("form").forEach(function (form) {
    var campos = form.querySelectorAll("input[data-password]");
    var confirmaciones = form.querySelectorAll("input[data-password-confirm]");
    if (!campos.length && !confirmaciones.length) return;
    var checks = [];
    campos.forEach(function (input) {
      var wrap = toggle(input);
      checks.push(input.dataset.password === "compacto" ? compacto(input, wrap) : lista(input, wrap));
    });
    confirmaciones.forEach(function (input) {
      var wrap = toggle(input);
      var msg = document.createElement("span");
      msg.className = "pass-short";
      msg.setAttribute("aria-live", "polite");
      wrap.insertAdjacentElement("afterend", msg);
      var origen = document.getElementById(input.dataset.passwordConfirm);
      checks.push(function () {
        var ok = !!input.value && origen && input.value === origen.value;
        msg.classList.toggle("ok", ok);
        msg.textContent = !input.value ? "" : (ok ? "✓ Coinciden" : "Las contraseñas no coinciden");
        return ok;
      });
    });
    var enviar = form.querySelectorAll("button[type=submit], button:not([type])");
    function revisar() {
      var ok = checks.map(function (c) { return c(); }).every(Boolean);
      enviar.forEach(function (b) { b.disabled = !ok; });
      return ok;
    }
    form.addEventListener("input", revisar);
    form.addEventListener("submit", function (e) { if (!revisar()) e.preventDefault(); });
    revisar();
  });
})();
