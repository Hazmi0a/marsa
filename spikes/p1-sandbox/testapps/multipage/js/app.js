// Relative script, relative fetch, localStorage counter, platform store API.
var R = window.__app = { errors: [] };
window.addEventListener('error', function (e) { R.errors.push(String(e.message)); });
R.color = getComputedStyle(document.getElementById('styled')).color;
var n = Number(localStorage.getItem('multi.counter') || 0) + 1;
localStorage.setItem('multi.counter', String(n));
sessionStorage.setItem('multi.tab', 'tab-' + n);
R.counter = n;
fetch('data.json').then(function (r) { return r.json(); }).then(function (j) { R.data = j.rows.length; })
  .catch(function (e) { R.data = 'failed ' + e.message; });
fetch('/data.json').then(function (r) { R.rootRelative = r.status; }).catch(function () { R.rootRelative = 'failed'; });
if (window.marsa) {
  marsa.store.set('multi.obj', { a: 1, list: [1, 2] }).then(function () {
    return marsa.store.get('multi.obj');
  }).then(function (v) { R.storeApi = v; return marsa.store.list('multi.'); })
    .then(function (ks) { R.storeList = ks; });
}
