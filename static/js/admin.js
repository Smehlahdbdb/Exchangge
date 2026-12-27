/* ShadowEchange — админ-панель: подтверждения, фоновое обновление курсов, меню. */
(function () {
  'use strict';

  var Shadow = window.Shadow || {};

  function sleep(ms) {
    return new Promise(function (resolve) { window.setTimeout(resolve, ms); });
  }

  function toast(message, type) {
    if (Shadow.toast) Shadow.toast(message, type);
  }

  /* ---- Меню админки на узких экранах ---- */
  var side = document.getElementById('adminSide');
  var menuBtn = document.querySelector('[data-admin-menu]');
  function closeMenu() {
    if (!side) return;
    side.classList.remove('is-open');
    document.body.classList.remove('admin-menu-open');
    if (menuBtn) menuBtn.setAttribute('aria-expanded', 'false');
  }
  if (side && menuBtn) {
    menuBtn.addEventListener('click', function (event) {
      event.stopPropagation();
      var open = side.classList.toggle('is-open');
      document.body.classList.toggle('admin-menu-open', open);
      menuBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
    side.addEventListener('click', function (event) {
      if (event.target && event.target.closest('a')) closeMenu();
    });
    document.addEventListener('click', function (event) {
      if (!side.classList.contains('is-open')) return;
      if (side.contains(event.target) || menuBtn.contains(event.target)) return;
      closeMenu();
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') closeMenu();
    });
  }

  /* ---- Подтверждение опасных действий ---- */
  Array.prototype.forEach.call(document.querySelectorAll('form[data-confirm]'), function (form) {
    if (form.hasAttribute('data-refresh-rates')) return;
    form.addEventListener('submit', function (event) {
      var text = form.getAttribute('data-confirm') || 'Подтвердить действие?';
      if (!window.confirm(text)) {
        event.preventDefault();
        return;
      }
      var btn = form.querySelector('button[type="submit"]');
      if (btn) {
        if (!btn.dataset.originalHtml) btn.dataset.originalHtml = btn.innerHTML;
        var loading = btn.getAttribute('data-loading-text');
        if (loading) {
          btn.disabled = true;
          btn.textContent = loading;
        }
      }
    });
  });

  /* ---- Обновление курсов из админки без блокировки страницы ---- */
  Array.prototype.forEach.call(document.querySelectorAll('form[data-refresh-rates]'), function (form) {
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      var btn = form.querySelector('button[type="submit"]');
      if (btn && btn.disabled) return;
      if (btn) {
        if (!btn.dataset.originalHtml) btn.dataset.originalHtml = btn.innerHTML;
        btn.disabled = true;
        btn.textContent = (btn.getAttribute('data-loading-text') || 'Обновляем курсы…').replace(/…+$/, '…');
      }

      function restoreButton() {
        if (!btn) return;
        btn.disabled = false;
        btn.innerHTML = btn.dataset.originalHtml || btn.innerHTML;
      }

      function gotoTarget() {
        var target = form.getAttribute('data-next') || '/admin';
        try {
          var url = new URL(target, window.location.origin);
          if (url.pathname === window.location.pathname && url.search === window.location.search) {
            if (url.hash) window.location.hash = url.hash;
            window.location.reload();
          } else {
            window.location.href = url.href;
          }
        } catch (err) {
          window.location.href = target;
        }
      }

      var fd = new FormData(form);
      fetch(form.action, {
        method: 'POST',
        body: fd,
        credentials: 'same-origin',
        headers: {
          'X-Requested-With': 'fetch',
          'Accept': 'application/json',
          'X-CSRF-Token': (Shadow.csrf ? Shadow.csrf() : '')
        }
      }).then(function (res) {
        return res.text().then(function (text) {
          var data = null;
          try { data = text ? JSON.parse(text) : null; } catch (err) { data = null; }
          if (!res.ok || !data || data.ok === false) {
            var message = (data && data.error && data.error.message) || 'Не удалось запустить обновление курсов.';
            throw new Error(message);
          }
          return data;
        });
      }).then(function (data) {
        var oldUpdated = data.old_updated_at || '';
        var started = !!data.started;
        toast(data.message || 'Обновление курсов запущено', 'info');

        var startedAt = Date.now();
        var maxWaitMs = 180000;
        var sawRefreshing = started;

        function check() {
          return fetch('/api/rates', {
            credentials: 'same-origin',
            cache: 'no-store',
            headers: { 'Accept': 'application/json' }
          }).then(function (res) { return res.json(); }).then(function (payload) {
            var rates = (payload && payload.rates) || {};
            var diag = (rates && rates.diagnostics) || (payload && payload.diagnostics) || {};
            var refreshing = !!(rates.diagnostics ? rates.diagnostics.refreshing : diag.refreshing);
            var currentUpdated = rates.updated_at || '';
            if (refreshing) sawRefreshing = true;
            var changed = !!(currentUpdated && currentUpdated !== oldUpdated);
            var elapsed = Date.now() - startedAt;

            if (changed && !refreshing) {
              toast('Курсы обновлены', 'success');
              gotoTarget();
              return;
            }
            if (!refreshing && !sawRefreshing && !started) {
              // Обновление не запускалось и не идёт (например, тестовый статический сервис).
              toast('Курсы уже актуальны', 'success');
              gotoTarget();
              return;
            }
            if (!refreshing && changed) {
              toast('Курсы обновлены', 'success');
              gotoTarget();
              return;
            }
            if (elapsed >= maxWaitMs) {
              restoreButton();
              toast('Обновление занимает больше времени. Проверьте раздел «Курсы и источник» чуть позже.', 'info');
              return;
            }
            window.setTimeout(check, 2500);
          }).catch(function () {
            if (Date.now() - startedAt >= maxWaitMs) {
              restoreButton();
              toast('Не удалось получить статус обновления курсов. Обновите страницу вручную.', 'error');
              return;
            }
            window.setTimeout(check, 3000);
          });
        }

        // Небольшая задержка, чтобы фоновый поток успел выставить флаг refreshing.
        window.setTimeout(check, 1200);
      }).catch(function (err) {
        restoreButton();
        toast(err.message || 'Не удалось запустить обновление курсов', 'error');
      });
    });
  });

  /* ---- Кнопки −/+ для спреда и лимитов ---- */
  Array.prototype.forEach.call(document.querySelectorAll('[data-step-target]'), function (btn) {
    btn.addEventListener('click', function () {
      var selector = btn.getAttribute('data-step-target');
      var input = selector ? document.querySelector(selector) : null;
      if (!input) return;
      var stepRaw = String(btn.getAttribute('data-step') || '0').replace(',', '.');
      var step = parseFloat(stepRaw);
      if (!isFinite(step)) step = 0;
      var current = parseFloat(String(input.value || '').replace(',', '.'));
      if (!isFinite(current)) current = parseFloat(input.getAttribute('min')) || 0;
      var next = Math.round((current + step) * 1000) / 1000;
      var min = parseFloat(input.getAttribute('min'));
      var max = parseFloat(input.getAttribute('max'));
      if (isFinite(min) && next < min) next = min;
      if (isFinite(max) && next > max) next = max;
      var decimals = stepRaw.indexOf('.') !== -1 ? stepRaw.split('.')[1].length : 0;
      input.value = decimals ? next.toFixed(decimals).replace(/\.?0+$/, '') : String(Math.round(next));
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
  });
})();
