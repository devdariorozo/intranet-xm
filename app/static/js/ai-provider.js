/* Configuración → Inteligencia artificial: presets por proveedor (URL base y
   modelos) y detección del proveedor por el prefijo de la llave. Solo corre si
   existe el formulario (Superadministrador). */
(function () {
  // Solo proveedores probados de punta a punta (chat, streaming, embeddings,
  // carga del calendario y errores): OpenAI y Gemini. Otro proveedor se agrega
  // cuando se desarrolle y pruebe (también en ai.PROVEEDORES del servidor).
  var PRESETS = {
    openai:   { base: "https://api.openai.com/v1",                          model: "gpt-4o-mini",                                     embed: "text-embedding-3-small" },
    gemini:   { base: "https://generativelanguage.googleapis.com/v1beta/openai/", model: "gemini-3.6-flash",                         embed: "gemini-embedding-001" }
  };
  var provider = document.getElementById("ai-provider");
  if (!provider) return;                  // sin formulario (rol admin): solo lectura
  var key = document.getElementById("ai-key");
  var base = document.getElementById("ai-base");
  var model = document.getElementById("ai-model");
  var embed = document.getElementById("ai-embed");

  var aviso = document.getElementById("ai-key-aviso");
  var guardado = null;                    // proveedor con el que se cargó la página

  // Al cambiar de proveedor, todos los campos quedan coherentes: el proveedor
  // trae su URL y modelos. Si el proveedor cambia, la llave guardada ya no sirve: se pide
  // una nueva (el servidor también lo exige).
  function apply(p) {
    var pr = PRESETS[p] || { base: "", model: "", embed: "" };
    base.value = pr.base;
    model.value = pr.model;
    embed.value = pr.embed;
    base.readOnly = true;                 // la URL la define el proveedor elegido
    // Solo se exige llave nueva si ya había una guardada (igual que el servidor).
    var cambia = guardado !== null && p !== guardado && key.dataset.guardada === "1";
    // El costeo depende del proveedor y del modelo: al cambiar de proveedor se
    // vacían precio, tasa y alerta y se piden de nuevo (no se arrastran valores).
    var otro = guardado !== null && p !== guardado;
    [["ai-precio", "precio por 1M de tokens del nuevo proveedor"], ["ai-tasa", "COP por USD (ej. 4000)"],
     ["ai-alerta", "0 = sin alerta"]].forEach(function (c) {
      var el = document.getElementById(c[0]);
      if (!el) return;
      if (otro) { el.value = ""; el.placeholder = c[1]; el.required = true; }
      else { el.value = el.defaultValue; el.required = false; }
    });
    key.required = cambia;
    if (aviso) aviso.hidden = !cambia;
    if (cambia) key.placeholder = "escribe la llave de este proveedor";
  }
  provider.addEventListener("change", function () { apply(provider.value); });

  // Detecta el proveedor por el prefijo de la clave y rellena solo
  function detect(v) {
    v = (v || "").trim();
    if (!v) return null;
    if (v.indexOf("AIza") === 0 || v.indexOf("AQ.") === 0) return "gemini";
    if (v.indexOf("sk-") === 0) return "openai";
    return null;
  }
  key.addEventListener("input", function () {
    var p = detect(key.value);
    if (p) { provider.value = p; apply(p); }
  });

  // Preseleccionar el proveedor según la configuración guardada
  (function initFromCfg() {
    var b = base.value.trim();
    var found = b.indexOf("googleapis") >= 0 ? "gemini" : "openai";
    provider.value = found;
    guardado = found;
    if (!b) base.value = PRESETS[found].base;   // guardada vacía = OpenAI: se muestra su URL
    base.readOnly = true;
  })();
})();
