/* Configuración → Correo (SMTP): la plantilla (Gmail, Outlook, Titan…) solo
   RELLENA servidor, puerto y seguridad; se pueden ajustar y todo se guarda en la
   base. Datos: window.PULSE_SMTP (app/services/smtp_providers.py, única fuente).

   Cuenta y remitente pertenecen al proveedor: al cambiarlo se VACÍAN usuario,
   contraseña, remitente y "Responder a" (el nombre visible se conserva) y se
   piden los del nuevo; si se vuelve al proveedor guardado, se restauran. Si
   cambian el servidor o el usuario y ya había contraseña, se pide la nueva. El
   servidor exige lo mismo (admin.settings_mail_save). */
(function () {
  var D = window.PULSE_SMTP || {};
  var prov = document.getElementById("smtp-provider");
  if (!prov) return;
  var host = document.getElementById("smtp-host"), port = document.getElementById("smtp-port");
  var sec = document.getElementById("smtp-sec"), user = document.getElementById("smtp-user");
  var pass = document.getElementById("smtp-pass"), aviso = document.getElementById("smtp-pass-aviso");
  var from = document.getElementById("smtp-from"), reply = document.getElementById("smtp-reply");
  var avisoProv = document.getElementById("smtp-prov-aviso");
  var inicial = { prov: prov.value, host: host.value.trim().toLowerCase(), port: port.value, sec: sec.value,
                  user: user.value.trim(), from: from.value, reply: reply.value,
                  phUser: user.placeholder, phPass: pass.placeholder, phFrom: from.placeholder };

  function cuentaDelProveedor(otro) {
    if (otro) {
      user.value = ""; pass.value = ""; from.value = ""; reply.value = "";
      user.placeholder = "cuenta del nuevo proveedor";
      pass.placeholder = "contraseña de la nueva cuenta";
      from.placeholder = "vacío = la nueva cuenta";
    } else {
      user.value = inicial.user; from.value = inicial.from; reply.value = inicial.reply;
      user.placeholder = inicial.phUser; pass.placeholder = inicial.phPass; from.placeholder = inicial.phFrom;
    }
    user.required = otro;
    if (avisoProv) avisoProv.hidden = !otro;
    var guardada = document.getElementById("smtp-pass-guardada");
    if (guardada) guardada.hidden = otro;     // la contraseña guardada es de la cuenta anterior
  }

  prov.addEventListener("change", function () {
    var otro = prov.value !== inicial.prov;
    var p = (D.providers || {})[prov.value];
    if (!otro) { host.value = inicial.host; port.value = inicial.port; sec.value = inicial.sec; }
    else if (p) { host.value = p.host; port.value = p.port; sec.value = p.security === "ssl" ? "ssl" : "starttls"; }
    cuentaDelProveedor(otro);
    revisar();
  });
  // El puerto típico acompaña a la seguridad elegida.
  sec.addEventListener("change", function () {
    if (sec.value === "ssl" && (!port.value || port.value === "587")) port.value = "465";
    if (sec.value === "starttls" && (!port.value || port.value === "465")) port.value = "587";
  });
  function revisar() {
    var cambia = prov.value !== inicial.prov || host.value.trim().toLowerCase() !== inicial.host ||
                 user.value.trim() !== inicial.user;
    var exigir = cambia && pass.dataset.guardada === "1";
    pass.required = exigir;
    if (aviso) aviso.hidden = !exigir || prov.value !== inicial.prov;   // con otro proveedor ya está el aviso general
  }
  host.addEventListener("input", revisar);
  user.addEventListener("input", revisar);
})();
