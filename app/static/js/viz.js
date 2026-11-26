/* Gráficos livianos del tablero (sin librerías externas).
   - pulseLineChart(el, {labels, values, unit}): línea de 2px + área suave,
     cuadrícula discreta, guía vertical y ayuda al pasar el mouse/dedo.
   - Ayuda emergente para cualquier elemento con data-tip (barras, KPIs).
   Colores por variables de tema (--series-1, --line, --ink-faint): el modo
   oscuro sale de tokens.css, no de una inversión automática. */
(function () {
  var NS = "http://www.w3.org/2000/svg";
  var tip = document.createElement("div");
  tip.className = "viz-tip";
  tip.setAttribute("role", "tooltip");
  tip.hidden = true;
  document.body.appendChild(tip);

  // Mismo formato que el resto de la app (miles con punto, decimales con coma).
  function fmt(n) { var v = Number(n); return window.fmtNum(v, v % 1 ? 1 : 0); }
  // Siempre texto plano (textContent): los nombres de usuario nunca se interpretan como HTML.
  function show(text, x, y) {
    tip.textContent = text;
    tip.hidden = false;
    var r = tip.getBoundingClientRect();
    var left = Math.min(Math.max(8, x - r.width / 2), window.innerWidth - r.width - 8);
    var top = y - r.height - 12;
    if (top < 8) top = y + 16;
    tip.style.left = left + "px";
    tip.style.top = top + "px";
  }
  function hide() { tip.hidden = true; }

  // Ayuda emergente genérica (barras y KPIs)
  document.addEventListener("pointerover", function (e) {
    var t = e.target.closest && e.target.closest("[data-tip]");
    if (!t) return;
    var r = t.getBoundingClientRect();
    show(t.getAttribute("data-tip"), r.left + r.width / 2, r.top);
  });
  document.addEventListener("pointerout", function (e) {
    if (e.target.closest && e.target.closest("[data-tip]")) hide();
  });

  function el(name, attrs) {
    var n = document.createElementNS(NS, name);
    for (var k in attrs) n.setAttribute(k, attrs[k]);
    return n;
  }

  // Paso "redondo" (1, 2, 2.5, 5 × 10^n) para 4 divisiones: ejes 0/10k/20k/30k/40k.
  function niceStep(v) {
    if (v <= 0) return 1;
    var raw = v / 4, p = Math.pow(10, Math.floor(Math.log10(raw))), m = raw / p;
    return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * p;
  }

  // Formatos por tipo de serie (mismo estilo que la app: miles con punto).
  var FORMATOS = {
    tokens: { valor: function (v) { return fmt(Math.round(v)) + " tokens"; },
              eje: function (v) { return v >= 1000 ? fmt(v / 1000) + " k" : fmt(v); } },
    usd:    { valor: function (v) { return "US$" + window.fmtNum(v, v > 0 && v < 1 ? 4 : 2); },
              eje: function (v) { return "US$" + window.fmtNum(v, v > 0 && v < 1 ? 3 : 2); } },
    cop:    { valor: function (v) { return "$" + fmt(Math.round(v)) + " COP"; },
              eje: function (v) { return "$" + (v >= 1000 ? fmt(v / 1000) + " k" : fmt(Math.round(v))); } }
  };

  // data: {labels, series: {clave: [valores]}, tipo: 'tokens'|'usd'|'cop', aria}
  // Devuelve {mostrar(tipo)} para cambiar la serie (un solo eje a la vez).
  window.pulseLineChart = function (host, data) {
    var labels = data.labels, tipo = data.tipo || "tokens", animar = true;
    // Series de conteo (ej. ingresos, mensajes): formato numérico con su unidad.
    function formato(k) {
      if (FORMATOS[k]) return FORMATOS[k];
      var u = (data.unidades || {})[k] || "";
      return { valor: function (v) { return fmt(Math.round(v)) + (u ? " " + u : ""); },
               eje: function (v) { return v >= 1000 ? fmt(v / 1000) + " k" : fmt(Math.round(v)); } };
    }
    function draw() {
      var values = data.series[tipo], F = formato(tipo);
      host.innerHTML = "";
      var W = host.clientWidth || 600, H = 220, pl = 64, pr = 12, pt = 12, pb = 28;
      var stepY = niceStep(Math.max.apply(null, values.concat([0])));
      if (!FORMATOS[tipo]) stepY = Math.max(1, Math.ceil(stepY));   // conteos: ejes en enteros
      var max = stepY * 4;
      var n = values.length, iw = W - pl - pr, ih = H - pt - pb;
      var x = function (i) { return pl + (n <= 1 ? iw / 2 : (i * iw) / (n - 1)); };
      var y = function (v) { return pt + ih - (v / max) * ih; };
      var svg = el("svg", { width: W, height: H, viewBox: "0 0 " + W + " " + H, role: "img",
        "aria-label": (data.aria || "Gráfico de línea") + " (" + tipo.toUpperCase() + ")" });
      for (var g = 0; g <= 4; g++) {
        var gv = stepY * g, gy = y(gv);
        svg.appendChild(el("line", { x1: pl, x2: W - pr, y1: gy, y2: gy, class: "viz-grid" }));
        var t = el("text", { x: pl - 8, y: gy + 4, class: "viz-axis", "text-anchor": "end" });
        t.textContent = F.eje(gv);
        svg.appendChild(t);
      }
      var step = Math.max(1, Math.ceil(n / (W < 520 ? 4 : 6)));
      labels.forEach(function (lb, i) {
        if (i % step && i !== n - 1) return;
        var t = el("text", { x: x(i), y: H - 8, class: "viz-axis", "text-anchor": "middle" });
        t.textContent = lb;
        svg.appendChild(t);
      });
      var pts = values.map(function (v, i) { return x(i) + "," + y(v); });
      svg.appendChild(el("polygon", { points: x(0) + "," + y(0) + " " + pts.join(" ") + " " + x(n - 1) + "," + y(0),
        class: "viz-area" }));
      var linea = el("polyline", { points: pts.join(" "), class: "viz-line" });
      svg.appendChild(linea);
      var guide = el("line", { y1: pt, y2: pt + ih, class: "viz-guide", visibility: "hidden" });
      var dot = el("circle", { r: 5, class: "viz-dot", visibility: "hidden" });
      svg.appendChild(guide); svg.appendChild(dot);
      var hit = el("rect", { x: pl, y: pt, width: iw, height: ih, fill: "transparent" });
      function at(evt) {
        var b = svg.getBoundingClientRect();
        var px = (evt.clientX - b.left) * (W / b.width);
        var i = Math.round(((px - pl) / iw) * (n - 1));
        i = Math.max(0, Math.min(n - 1, i));
        guide.setAttribute("x1", x(i)); guide.setAttribute("x2", x(i));
        dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(values[i]));
        guide.setAttribute("visibility", "visible"); dot.setAttribute("visibility", "visible");
        // La ayuda muestra siempre las tres medidas del día.
        var lineas = [labels[i]];
        Object.keys(data.series).forEach(function (k) { lineas.push(formato(k).valor(data.series[k][i])); });
        show(lineas.join("\n"), b.left + (x(i) * b.width) / W, b.top + (y(values[i]) * b.height) / H);
      }
      hit.addEventListener("pointermove", at);
      hit.addEventListener("pointerdown", at);
      hit.addEventListener("pointerleave", function () {
        guide.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); hide();
      });
      svg.appendChild(hit);
      host.appendChild(svg);
      // Animación: la línea se dibuja de izquierda a derecha (sin movimiento si el
      // sistema pide "reducir movimiento").
      if (animar && !window.matchMedia("(prefers-reduced-motion: reduce)").matches && linea.getTotalLength) {
        var L = linea.getTotalLength();
        linea.style.strokeDasharray = L; linea.style.strokeDashoffset = L;
        linea.getBoundingClientRect();
        linea.style.transition = "stroke-dashoffset 1.1s cubic-bezier(.22,.61,.36,1)";
        linea.style.strokeDashoffset = "0";
      }
      animar = false;
    }
    draw();
    var rt;
    window.addEventListener("resize", function () { clearTimeout(rt); rt = setTimeout(draw, 150); });
    return { mostrar: function (t) { if (data.series[t]) { tipo = t; animar = true; draw(); } } };
  };
})();
