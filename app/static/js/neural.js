/* Fondo animado tipo "red neuronal / conexiones de IA" para la pantalla de login.
   Nodos que se desplazan lentamente y se unen con líneas cuando están cerca.
   Usa el rojo de la marca (variable CSS --brand). Movimiento suave y garantizado
   mediante temporizador (no depende de requestAnimationFrame). */
(function () {
  var canvas = document.getElementById("neural-bg");
  if (!canvas) return;
  var ctx = canvas.getContext("2d");
  var DPR = Math.min(window.devicePixelRatio || 1, 2);
  // Velocidad del desplazamiento: visible pero suave (igual para todos, ya que
  // el movimiento fue solicitado explícitamente).
  var SPEED = 1.3;
  var W = 0, H = 0, nodes = [];

  function brandRgb() {
    var c = (getComputedStyle(document.documentElement).getPropertyValue("--brand") || "").trim() || "#ca272e";
    c = c.replace("#", "");
    if (c.length === 3) c = c[0] + c[0] + c[1] + c[1] + c[2] + c[2];
    var n = parseInt(c, 16);
    if (isNaN(n)) n = 0xca272e;
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }

  function seed() {
    W = canvas.width = Math.max(1, Math.floor(window.innerWidth * DPR));
    H = canvas.height = Math.max(1, Math.floor(window.innerHeight * DPR));
    canvas.style.width = window.innerWidth + "px";
    canvas.style.height = window.innerHeight + "px";
    var count = Math.max(30, Math.min(110, Math.floor((window.innerWidth * window.innerHeight) / 15000)));
    nodes = [];
    for (var i = 0; i < count; i++) {
      nodes.push({
        x: Math.random() * W, y: Math.random() * H,
        vx: (Math.random() - 0.5) * SPEED * DPR,
        vy: (Math.random() - 0.5) * SPEED * DPR
      });
    }
  }

  function frame() {
    // Auto-corrección: si el tamaño cambió (o aún no estaba listo), re-siembra.
    var wNow = Math.max(1, Math.floor(window.innerWidth * DPR));
    var hNow = Math.max(1, Math.floor(window.innerHeight * DPR));
    if (wNow !== W || hNow !== H || nodes.length === 0) seed();

    var rgb = brandRgb();
    var maxDist = 150 * DPR;
    ctx.clearRect(0, 0, W, H);

    for (var i = 0; i < nodes.length; i++) {
      var a = nodes[i];
      a.x += a.vx; a.y += a.vy;
      if (a.x < 0 || a.x > W) a.vx *= -1;
      if (a.y < 0 || a.y > H) a.vy *= -1;
      for (var j = i + 1; j < nodes.length; j++) {
        var b = nodes[j];
        var dx = a.x - b.x, dy = a.y - b.y;
        var d = Math.sqrt(dx * dx + dy * dy);
        if (d < maxDist) {
          var op = (1 - d / maxDist) * 0.45;
          ctx.strokeStyle = "rgba(" + rgb[0] + "," + rgb[1] + "," + rgb[2] + "," + op + ")";
          ctx.lineWidth = DPR;
          ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
        }
      }
    }
    ctx.fillStyle = "rgba(" + rgb[0] + "," + rgb[1] + "," + rgb[2] + ",0.75)";
    for (var k = 0; k < nodes.length; k++) {
      ctx.beginPath();
      ctx.arc(nodes[k].x, nodes[k].y, 1.7 * DPR, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  seed();
  frame();
  // ~30 fps: fluido y garantizado en cualquier navegador/entorno.
  setInterval(frame, 1000 / 30);
})();
