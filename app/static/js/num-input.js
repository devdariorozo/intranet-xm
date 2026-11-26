/* Campos numéricos con formato colombiano mientras se escribe:
   data-num="int" -> 200.000 (miles con punto)
   data-num="dec" -> 0,3 (coma decimal, hasta 4 decimales)
   El servidor acepta el valor con formato (no hace falta limpiarlo al enviar).
   En Configuración → IA además muestra cuánto cuesta el tope de cada usuario. */
(function () {
  var campos = document.querySelectorAll("input[data-num]");
  if (!campos.length) return;

  function agrupar(ent) { return ent.replace(/^0+(?=\d)/, "").replace(/\B(?=(\d{3})+(?!\d))/g, "."); }

  function formatear(el) {
    var v = el.value, dec = el.dataset.num === "dec";
    if (dec) {
      if (v.indexOf(",") < 0 && /\.$/.test(v)) v = v.slice(0, -1) + ",";   // "0." se toma como "0,"
      var partes = v.replace(/[^\d,]/g, "").split(",");
      var ent = agrupar(partes[0] || (partes.length > 1 ? "0" : ""));
      return partes.length > 1 ? ent + "," + partes.slice(1).join("").slice(0, 4) : ent;
    }
    return agrupar(v.replace(/\D/g, ""));
  }

  function valor(el) {   // número para calcular
    var t = (el.value || "").replace(/\./g, "").replace(",", ".");
    return parseFloat(t) || 0;
  }

  campos.forEach(function (el) {
    el.addEventListener("input", function () {
      // conservar el cursor: cuántos dígitos había a su derecha
      var derecha = el.value.slice(el.selectionStart || 0).replace(/[^\d,]/g, "").length;
      el.value = formatear(el);
      var pos = el.value.length, cuenta = 0;
      while (pos > 0 && cuenta < derecha) { pos--; if (/[\d,]/.test(el.value[pos])) cuenta++; }
      try { el.setSelectionRange(pos, pos); } catch (e) { /* algunos tipos no lo permiten */ }
      equivalencia();
    });
  });

  var salida = document.getElementById("ai-equivale");
  function equivalencia() {
    if (!salida) return;
    var precio = document.getElementById("ai-precio"), tasa = document.getElementById("ai-tasa"),
        tope = document.getElementById("ai-tope");
    if (!precio || !tasa || !tope) return;
    var t = valor(tope), usd = t / 1e6 * valor(precio), cop = usd * valor(tasa);
    salida.textContent = t
      ? "Con estos valores, el tope de cada usuario (" + window.fmtNum(t) + " tokens) cuesta como máximo US$" +
        window.fmtNum(usd, usd > 0 && usd < 1 ? 4 : 2) + " ≈ $" + window.fmtNum(Math.round(cop)) + " COP al mes."
      : "Sin tope: cada usuario puede usar el asistente sin límite mensual (hasta que se acabe el saldo de la cuenta).";
  }
  equivalencia();

  // Debajo de la alerta: a cuántos tokens y a qué % del tope equivale. Si no es
  // menor que el costo del tope, se marca en rojo y no deja guardar.
  var alertaEl = document.getElementById("ai-alerta"), calc = document.getElementById("ai-alerta-calc");
  function calcularAlerta() {
    if (!alertaEl || !calc) return;
    var precio = valor(document.getElementById("ai-precio")), tasa = valor(document.getElementById("ai-tasa")),
        tope = valor(document.getElementById("ai-tope")), alerta = valor(alertaEl);
    var copPorToken = precio * tasa / 1e6, costoTope = tope * copPorToken, msg = "", mal = false;
    if (!alerta) msg = "Sin alerta de gasto.";
    else if (!copPorToken) { msg = "Con precio 0 no hay gasto en pesos: deja la alerta en 0."; mal = true; }
    else {
      var tokens = alerta / copPorToken;
      msg = "$" + window.fmtNum(alerta) + " ≈ " + window.fmtNum(Math.round(tokens)) + " tokens";
      if (tope) {
        var pct = alerta / costoTope * 100;
        msg += " · " + window.fmtNum(pct, pct < 10 && pct % 1 ? 1 : 0) + " % del tope ($" + window.fmtNum(Math.round(costoTope)) + ").";
        if (alerta >= costoTope) {
          mal = true;
          msg = "Debe ser menor que lo que cuesta el tope ($" + window.fmtNum(Math.round(costoTope)) +
                "): así nunca avisaría a tiempo. " + msg;
        }
      } else msg += " (sin tope: la alerta es libre).";
    }
    calc.textContent = msg;
    calc.classList.toggle("mal", mal);
    alertaEl.setCustomValidity(mal ? msg : "");
  }
  ["ai-precio", "ai-tasa", "ai-tope", "ai-alerta"].forEach(function (id) {
    var el = document.getElementById(id);
    if (el) el.addEventListener("input", calcularAlerta);
  });
  calcularAlerta();
})();
