/* Aplica el tema lo antes posible para evitar parpadeo.
   Preferencia: data-theme del servidor (usuario) > localStorage > sistema. */
(function () {
  var root = document.documentElement;
  var serverTheme = root.getAttribute("data-theme"); // 'system' | 'light' | 'dark' | null
  var stored = null;
  try { stored = localStorage.getItem("pulse-theme"); } catch (e) {}

  var theme = serverTheme && serverTheme !== "system" ? serverTheme : (stored && stored !== "system" ? stored : "light");
  applyTheme(theme);

  function applyTheme(t) {
    if (t !== "light" && t !== "dark") t = "light";
    root.setAttribute("data-theme", t);
    try { localStorage.setItem("pulse-theme", t); } catch (e) {}
    // Marca el botón activo si existe la barra
    document.querySelectorAll(".theme-toggle button").forEach(function (b) {
      b.classList.toggle("active", b.dataset.theme === t);
    });
  }

  // Expone para los botones del toggle
  window.pulseSetTheme = function (t, persistToServer) {
    applyTheme(t);
    if (persistToServer) {
      var f = document.getElementById("theme-form-" + t);
      if (f) f.submit();
    }
  };
})();
