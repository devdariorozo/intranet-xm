/* Restaurar en lote (solo Superadministrador): "Todos" marca la lista y se
   puede desmarcar a quien no; el botón se habilita con al menos uno marcado.
   Marcado: #restore-todos, .restore-user, #restore-count, #restore-btn. */
(function () {
  var todos = document.getElementById("restore-todos");
  if (!todos) return;
  var marcas = Array.prototype.slice.call(document.querySelectorAll(".restore-user"));
  var cont = document.getElementById("restore-count"), btn = document.getElementById("restore-btn");
  function sync() {
    var n = marcas.filter(function (c) { return c.checked; }).length;
    todos.checked = n === marcas.length && n > 0;
    todos.indeterminate = n > 0 && n < marcas.length;
    if (cont) cont.textContent = n + " de " + marcas.length + " seleccionado(s)";
    if (btn) btn.disabled = n === 0;
  }
  todos.addEventListener("change", function () { marcas.forEach(function (c) { c.checked = todos.checked; }); sync(); });
  marcas.forEach(function (c) { c.addEventListener("change", sync); });
  if (!marcas.length) todos.disabled = true;
  sync();
})();
