/* Cierre de sesión al cerrar la intranet o el navegador (tarea 1962, ver app/sesiones.py).

   - Mientras haya una pestaña abierta, avisa al servidor cada minuto ("pulso").
     Si no llega ningún pulso (todas las pestañas cerradas, navegador cerrado o
     equipo apagado o suspendido), el servidor cierra la sesión.
   - Al cerrar una pestaña avisa al servidor (sendBeacon). Las demás pestañas
     abiertas lo oyen (BroadcastChannel) y responden con su pulso, para que la
     sesión siga viva mientras quede alguna; una recarga o un clic a otra página
     también la mantiene.
   - Si el servidor responde 401, la sesión ya terminó: la pestaña va al login.
   El pulso no cuenta como actividad: la inactividad se mide por lo que hace el usuario. */
(function () {
  var cfg = document.getElementById("sesion-cfg");
  if (!cfg) return;
  var cada = (parseInt(cfg.getAttribute("data-pulso"), 10) || 60) * 1000;
  var meta = document.querySelector('meta[name="csrf-token"]');
  var tk = meta ? meta.getAttribute("content") : "";
  var canal = "BroadcastChannel" in window ? new BroadcastChannel("pulse-sesion") : null;
  var saliendo = false;

  function alLogin(url) { if (!saliendo) { saliendo = true; location.replace(url || "/login"); } }

  function pulso() {
    if (saliendo) return;
    fetch("/sesion/pulso", { method: "POST", credentials: "same-origin", headers: { "X-CSRF-Token": tk } })
      .then(function (r) {
        if (r.status === 401) return r.json().then(function (d) { alLogin(d && d.login); }, function () { alLogin(); });
      })
      .catch(function () { /* sin red: el servidor decide al volver */ });
  }

  setInterval(pulso, cada);
  // Al volver a la pestaña (o restaurarla de la caché del navegador) se confirma de inmediato.
  document.addEventListener("visibilitychange", function () { if (document.visibilityState === "visible") pulso(); });
  window.addEventListener("pageshow", function (e) { if (e.persisted) pulso(); });

  if (canal) {
    // Otra pestaña se cerró: esta sigue abierta, así que lo confirma (con un
    // pequeño retraso para llegar DESPUÉS del aviso de cierre).
    canal.onmessage = function (e) { if (e.data === "cerrando") setTimeout(pulso, 2000); };
  }

  window.addEventListener("pagehide", function () {
    if (saliendo) return;
    var datos = new FormData();
    datos.append("csrf_token", tk);
    if (navigator.sendBeacon) navigator.sendBeacon("/sesion/cerrando", datos);
    if (canal) canal.postMessage("cerrando");
  });
})();
