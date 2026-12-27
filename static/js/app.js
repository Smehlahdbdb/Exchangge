/* ShadowEchange — общий клиент: Telegram WebApp, API, уведомления, копирование, меню. */
(function () {
  'use strict';

  var cfg = window.__SHADOW__ || {};
  var site = cfg.site || {};
  var tg = (window.Telegram && window.Telegram.WebApp) ? window.Telegram.WebApp : null;
  var initData = '';
  var tgUser = null;
  var startParam = '';
  var linkedOrderToken = '';
  var autoLinkStarted = false;

  if (tg) {
    try {
      if (typeof tg.ready === 'function') tg.ready();
      if (typeof tg.expand === 'function') tg.expand();
      if (typeof tg.setHeaderColor === 'function') tg.setHeaderColor('#050708');
      if (typeof tg.setBackgroundColor === 'function') tg.setBackgroundColor('#050708');
      if (typeof tg.disableVerticalSwipes === 'function') tg.disableVerticalSwipes();
    } catch (err) { /* старые версии Telegram не поддерживают часть методов */ }
    initData = tg.initData || '';
    tgUser = (tg.initDataUnsafe && tg.initDataUnsafe.user) || null;
    startParam = (tg.initDataUnsafe && tg.initDataUnsafe.startParam) || '';
  }

  var inTelegram = !!(tg && (initData || (tg.platform && tg.platform !== 'unknown')));
  if (!inTelegram) {
    try {
      var boot = (window.location.search || '') + (window.location.hash || '');
      inTelegram = /tgWebApp/i.test(boot) || window.sessionStorage.getItem('shadow-tg') === '1';
    } catch (err) { inTelegram = false; }
  }
  if (inTelegram) {
    document.documentElement.classList.add('tg-webapp');
    try { window.sessionStorage.setItem('shadow-tg', '1'); } catch (err) { /* ignore */ }
  }

  try {
    var params = new URLSearchParams(window.location.search);
    if (!initData) initData = params.get('tgWebAppData') || '';
    if (!startParam) startParam = params.get('tgWebAppStartParam') || '';
    if (!startParam && window.location.hash) {
      var hashParams = new URLSearchParams(window.location.hash.replace(/^#/, ''));
      startParam = hashParams.get('tgWebAppStartParam') || '';
    }
  } catch (err) { /* ignore */ }

  function meta(name) {
    var node = document.querySelector('meta[name="' + name + '"]');
    return node ? (node.getAttribute('content') || '') : '';
  }

  function csrf() {
    return meta('csrf-token') || cfg.csrfToken || '';
  }

  function authHeaders(extra) {
    var headers = new Headers(extra || {});
    if (initData) headers.set('X-Telegram-Init-Data', initData);
    return headers;
  }

  var gateChecking = false;
  function redirectToUnlock() {
    if (inTelegram || gateChecking) return;
    var p = window.location.pathname || '/';
    if (p === '/unlock' || p === '/admin' || p.indexOf('/admin/') === 0 ||
        (p.indexOf('/order/') === 0 && p !== '/order/new')) return;
    gateChecking = true;
    var next = p + (window.location.search || '') + (window.location.hash || '');
    window.location.replace('/unlock?next=' + encodeURIComponent(next));
  }

  function api(path, options) {
    options = options || {};
    var method = String(options.method || 'GET').toUpperCase();
    var headers = authHeaders(options.headers);
    headers.set('Accept', 'application/json');
    if (method !== 'GET' && method !== 'HEAD') headers.set('X-CSRF-Token', csrf());
    var body = options.body;
    if (Object.prototype.hasOwnProperty.call(options, 'json')) {
      body = JSON.stringify(options.json);
      headers.set('Content-Type', 'application/json');
    } else if (body && !(body instanceof FormData) && typeof body === 'object') {
      body = JSON.stringify(body);
      headers.set('Content-Type', 'application/json');
    }
    var fetchOptions = {
      method: method,
      headers: headers,
      credentials: 'same-origin',
      cache: 'no-store'
    };
    if (body !== undefined && body !== null && method !== 'GET' && method !== 'HEAD') {
      fetchOptions.body = body;
    }
    return fetch(path, fetchOptions).then(function (res) {
      return res.text().then(function (text) {
        var data = null;
        if (text) {
          try { data = JSON.parse(text); } catch (err) { data = null; }
        }
        if (!res.ok || (data && data.ok === false)) {
          var info = (data && data.error) || {};
          var error = new Error(info.message || ('Ошибка запроса (' + res.status + '). Попробуйте ещё раз.'));
          error.status = res.status;
          error.code = info.code || '';
          error.field = info.field || '';
          error.payload = data;
          if (error.code === 'access_denied') redirectToUnlock();
          throw error;
        }
        return data || {};
      });
    });
  }

  // Закрытый сайт: в обычном браузере без пароля сразу уводим на страницу входа.
  // В Telegram Mini App (включая Telegram Web/iframe) проверка проходит по initData без cookie.
  if (site.private_site && !inTelegram) {
    var _p = window.location.pathname || '/';
    if (_p !== '/unlock' && _p !== '/admin' && _p.indexOf('/admin/') !== 0 &&
        !(_p.indexOf('/order/') === 0 && _p !== '/order/new')) {
      fetch('/api/rates', { headers: authHeaders({ 'Accept': 'application/json' }), credentials: 'same-origin', cache: 'no-store' })
        .then(function (res) { if (res.status === 401) redirectToUnlock(); })
        .catch(function () {});
    }
  }

  function toast(message, type) {
    if (!message) return;
    var stack = document.getElementById('toastStack');
    if (!stack) {
      stack = document.createElement('div');
      stack.id = 'toastStack';
      stack.className = 'toast-stack';
      stack.setAttribute('aria-live', 'polite');
      document.body.appendChild(stack);
    }
    type = type || 'info';
    var item = document.createElement('div');
    item.className = 'toast toast-' + type;
    item.setAttribute('role', type === 'error' ? 'alert' : 'status');
    var icon = document.createElement('span');
    icon.className = 'toast-icon';
    icon.setAttribute('aria-hidden', 'true');
    icon.textContent = type === 'error' ? '!' : (type === 'success' ? '✓' : 'i');
    var text = document.createElement('span');
    text.className = 'toast-text';
    text.textContent = String(message);
    item.appendChild(icon);
    item.appendChild(text);
    stack.appendChild(item);
    window.setTimeout(function () {
      item.classList.add('is-hide');
      window.setTimeout(function () {
        if (item.parentNode) item.parentNode.removeChild(item);
      }, 320);
    }, type === 'error' ? 6500 : 4200);
  }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text);
    }
    return new Promise(function (resolve, reject) {
      try {
        var area = document.createElement('textarea');
        area.value = text;
        area.setAttribute('readonly', '');
        area.style.position = 'fixed';
        area.style.left = '-9999px';
        document.body.appendChild(area);
        area.select();
        var ok = document.execCommand('copy');
        document.body.removeChild(area);
        if (ok) resolve(); else reject(new Error('copy failed'));
      } catch (err) { reject(err); }
    });
  }

  function copyFromTrigger(trigger) {
    var text = '';
    var targetSel = trigger.getAttribute('data-copy-target');
    if (targetSel) {
      var target = document.querySelector(targetSel);
      text = target ? (target.textContent || '').trim() : '';
    } else {
      text = trigger.getAttribute('data-copy') || '';
    }
    if (!text) {
      toast('Нечего копировать', 'error');
      return;
    }
    copyText(text).then(function () {
      toast('Скопировано', 'success');
    }).catch(function () {
      toast('Не удалось скопировать. Выделите текст вручную.', 'error');
    });
  }

  function pad2(n) {
    return n < 10 ? '0' + n : String(n);
  }

  function formatDateTime(iso) {
    if (!iso) return '—';
    var date = new Date(iso);
    if (isNaN(date.getTime())) return String(iso);
    var local = new Date(date.getTime() + 3 * 60 * 60 * 1000);
    return pad2(local.getUTCDate()) + '.' + pad2(local.getUTCMonth() + 1) + '.' +
      local.getUTCFullYear() + ' ' + pad2(local.getUTCHours()) + ':' + pad2(local.getUTCMinutes());
  }

  function formatNumber(value, decimals, opts) {
    opts = opts || {};
    var raw = String(value === null || value === undefined ? '' : value).trim().replace(/\s+/g, '').replace(',', '.');
    var num = Number(raw);
    if (raw === '' || !isFinite(num)) return String(value === null || value === undefined ? '—' : value);
    var places = Math.max(0, Math.min(12, decimals === undefined ? 2 : decimals));
    var fixed = num.toFixed(places);
    var parts = fixed.split('.');
    var whole = parts[0].replace('-', '');
    var frac = parts[1] || '';
    whole = whole.replace(/\B(?=(\d{3})+(?!\d))/g, '\u00A0');
    if (opts.trim && frac) {
      frac = frac.replace(/0+$/, '');
      var minDec = opts.minDecimals || 0;
      if (frac.length < minDec) frac = frac.padEnd(minDec, '0');
    }
    var negative = num < 0 && Number(fixed) !== 0;
    return (negative ? '−' : '') + whole + (frac ? ',' + frac : '');
  }

  function currencyLabel(code) {
    if (cfg.crypto && cfg.crypto[code]) return code;
    if (cfg.fiats && cfg.fiats[code]) return cfg.fiats[code].symbol;
    return code || '';
  }

  function formatAmount(value, code, opts) {
    opts = opts || {};
    var crypto = cfg.crypto && cfg.crypto[code];
    var decimals = crypto ? Number(crypto.decimals || 6) : 2;
    var trim = opts.trim !== undefined ? opts.trim : !!crypto;
    return formatNumber(value, decimals, { trim: trim, minDecimals: opts.minDecimals || 0 }) + ' ' + currencyLabel(code);
  }

  function formatRate(value, asset, fiat, decimals) {
    var symbol = (cfg.fiats && cfg.fiats[fiat] && cfg.fiats[fiat].symbol) || fiat;
    var places = decimals === undefined ? ((cfg.fiats && cfg.fiats[fiat]) ? 4 : 8) : decimals;
    return '1 ' + asset + ' = ' + formatNumber(value, places, { trim: true, minDecimals: 2 }) + ' ' + symbol;
  }

  function renderTgUser() {
    var nodes = document.querySelectorAll('[data-tg-user]');
    if (!tgUser) return;
    var name = [tgUser.first_name, tgUser.last_name].filter(Boolean).join(' ') || tgUser.username || 'Telegram';
    Array.prototype.forEach.call(nodes, function (node) {
      node.textContent = '';
      var avatar = document.createElement('span');
      avatar.className = 'tg-user-avatar';
      avatar.setAttribute('aria-hidden', 'true');
      avatar.textContent = (name.charAt(0) || 'T').toUpperCase();
      var label = document.createElement('span');
      label.className = 'tg-user-name';
      label.textContent = name;
      node.appendChild(avatar);
      node.appendChild(label);
      node.hidden = false;
      node.title = 'Вы вошли через Telegram';
    });
  }

  /* ---- Мои заявки в Mini App: подтягиваем заявки, привязанные к Telegram ---- */
  function makeEl(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function emptyOrdersNode() {
    var wrap = makeEl('div', 'empty-state');
    wrap.setAttribute('data-my-orders-empty', '');
    var visual = makeEl('div', 'empty-visual');
    visual.setAttribute('aria-hidden', 'true');
    visual.appendChild(makeEl('span', 'empty-orb'));
    visual.appendChild(makeEl('span', 'empty-ring'));
    visual.appendChild(makeEl('span', 'empty-glyph', '◈'));
    wrap.appendChild(visual);
    wrap.appendChild(makeEl('h2', '', 'Пока нет ни одной заявки'));
    wrap.appendChild(makeEl('p', '', 'Создайте первую заявку — она появится здесь, и её можно будет отслеживать по статусам. Если вы уже создавали заявку с другого устройства, откройте её по сохранённой ссылке.'));
    var actions = makeEl('div', 'empty-actions');
    var sell = makeEl('a', 'btn btn-primary btn-lg', 'Создать заявку');
    sell.href = '/';
    sell.appendChild(makeEl('span', '', ' →'));
    sell.lastChild.setAttribute('aria-hidden', 'true');
    actions.appendChild(sell);
    wrap.appendChild(actions);
    return wrap;
  }

  function orderCardNode(order) {
    var card = makeEl('article', 'my-order-card');
    var main = makeEl('div', 'my-order-main');
    var top = makeEl('div', 'my-order-top');
    var cinfo = (cfg.crypto && cfg.crypto[order.asset]) || { symbol: order.asset, color: '#9EFF42' };
    var icon = makeEl('span', 'asset-icon', cinfo.symbol);
    icon.style.setProperty('--c', cinfo.color);
    var info = makeEl('div');
    info.appendChild(makeEl('strong', '', order.pair_label || (order.asset + ' → ' + (order.fiat || order.receive_asset || ''))));
    var dirLabel = order.direction === 'sell' ? 'Криптовалюта → Фиат' : (order.direction === 'swap' ? 'Криптовалюта → Криптовалюта' : 'Фиат → Криптовалюта');
    info.appendChild(makeEl('small', '', order.order_number + ' · ' + dirLabel + ' · ' + formatDateTime(order.created_at) + ' МСК'));
    top.appendChild(icon);
    top.appendChild(info);
    main.appendChild(top);
    var amounts = makeEl('div', 'my-order-amounts');
    amounts.appendChild(makeEl('span', '', formatAmount(order.amount_send, order.send_code)));
    var arrow = makeEl('span', 'arrow', '→');
    arrow.setAttribute('aria-hidden', 'true');
    amounts.appendChild(arrow);
    amounts.appendChild(makeEl('b', '', formatAmount(order.amount_receive, order.receive_code)));
    main.appendChild(amounts);

    var side = makeEl('div', 'my-order-side');
    side.appendChild(makeEl('span', 'status-pill status-' + (order.status_tone || 'muted'), order.status_label || order.status));
    var link = makeEl('a', 'btn btn-outline btn-sm', 'Открыть');
    link.href = '/order/' + encodeURIComponent(order.public_token);
    var arr = makeEl('span', '', ' →');
    arr.setAttribute('aria-hidden', 'true');
    link.appendChild(arr);
    side.appendChild(link);
    card.appendChild(main);
    card.appendChild(side);
    return card;
  }

  function refreshMyOrders() {
    var page = document.querySelector('.my-orders-page');
    if (!page) return;
    var container = page.querySelector('.container');
    if (!container) return;
    var existingList = container.querySelector('[data-my-orders]');
    var existingEmpty = container.querySelector('[data-my-orders-empty]');
    var note = container.querySelector('.my-orders-note');
    var lastSignature = '';

    function apply(orders) {
      var signature = JSON.stringify(orders.map(function (o) {
        return [o.order_number, o.status, o.amount_send, o.amount_receive, o.updated_at];
      }));
      if (signature === lastSignature) return;
      lastSignature = signature;
      var node;
      if (orders.length) {
        node = makeEl('div', 'my-orders-list');
        node.setAttribute('data-my-orders', '');
        orders.forEach(function (o) { node.appendChild(orderCardNode(o)); });
      } else {
        node = emptyOrdersNode();
      }
      var current = container.querySelector('[data-my-orders], [data-my-orders-empty]');
      if (current) {
        current.replaceWith(node);
      } else if (note) {
        container.insertBefore(node, note);
      } else {
        container.appendChild(node);
      }
    }

    function load() {
      if (document.hidden) return;
      api('/api/my-orders').then(function (data) {
        if (data && Array.isArray(data.orders)) apply(data.orders);
      }).catch(function () { /* тихо: при ошибке остаётся серверный список */ });
    }

    load();
    window.setInterval(load, 15000);
  }

  function runAutoLink() {
    if (autoLinkStarted) return;
    autoLinkStarted = true;
    if (!initData || !startParam || startParam.indexOf('ord_') !== 0) return;
    var token = startParam.slice(4).trim();
    if (!/^[A-Za-z0-9_-]{12,80}$/.test(token)) return;
    var targetPath = '/order/' + token;
    var root = document.querySelector('[data-order-root]');
    var alreadyLinked = root && root.getAttribute('data-token') === token && root.getAttribute('data-telegram-linked') === 'true';
    if (alreadyLinked) return;
    var guardKey = 'shadow-link-' + token;

    // Если мы уже на этой заявке и сервер её ещё не видит привязанной — не зацикливаем перезагрузку.
    if (window.location.pathname === targetPath) {
      try {
        if (window.sessionStorage.getItem(guardKey) === '1') return;
        window.sessionStorage.setItem(guardKey, '1');
      } catch (err) { /* ignore */ }
    }

    api('/api/webapp/link', { method: 'POST', json: { token: token } }).then(function () {
      linkedOrderToken = token;
      try { window.sessionStorage.removeItem(guardKey); } catch (err) { /* ignore */ }
      if (window.location.pathname !== targetPath) {
        window.location.replace(targetPath);
      } else {
        window.location.reload();
      }
    }).catch(function (err) {
      try { window.sessionStorage.removeItem(guardKey); } catch (e) { /* ignore */ }
      if (window.location.pathname === targetPath && root) {
        // Пользователь уже на заявке — просто покажем мягкое уведомление.
        toast(err.message || 'Не удалось привязать Telegram к заявке', 'error');
      }
    });
  }

  function setupMiniAppChrome() {
    if (!inTelegram) return;
    var path = window.location.pathname || '/';
    var tab = 'home';
    if (path.indexOf('/orders') === 0 || path.indexOf('/order/') === 0) tab = 'orders';
    else if (path.indexOf('/rules') === 0 || path.indexOf('/terms') === 0 || path.indexOf('/aml') === 0) tab = 'rules';
    Array.prototype.forEach.call(document.querySelectorAll('[data-tg-tab]'), function (link) {
      link.classList.toggle('is-active', link.getAttribute('data-tg-tab') === tab);
    });
    if (tg && tg.BackButton) {
      var atRoot = path === '/' || path === '/mini';
      try {
        if (atRoot) tg.BackButton.hide();
        else {
          tg.BackButton.show();
          tg.BackButton.onClick(function () {
            if (window.history.length > 1) window.history.back();
            else window.location.href = '/';
          });
        }
      } catch (err) { /* ignore */ }
    }
  }

  function initUI() {
    setupMiniAppChrome();
    renderTgUser();
    runAutoLink();
    refreshMyOrders();

    var header = document.querySelector('[data-header]');
    function onScroll() {
      if (header) header.classList.toggle('is-scrolled', window.scrollY > 12);
    }
    onScroll();
    window.addEventListener('scroll', onScroll, { passive: true });

    var navToggle = document.querySelector('[data-nav-toggle]');
    var nav = document.getElementById('mainNav');
    function closeNav() {
      if (!nav || !navToggle) return;
      nav.classList.remove('is-open');
      document.body.classList.remove('nav-open');
      navToggle.setAttribute('aria-expanded', 'false');
      navToggle.setAttribute('aria-label', 'Открыть меню');
    }
    if (navToggle && nav) {
      navToggle.addEventListener('click', function () {
        var open = nav.classList.toggle('is-open');
        document.body.classList.toggle('nav-open', open);
        navToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
        navToggle.setAttribute('aria-label', open ? 'Закрыть меню' : 'Открыть меню');
      });
      nav.addEventListener('click', function (event) {
        if (event.target && event.target.closest('a')) closeNav();
      });
      window.addEventListener('resize', function () {
        if (window.innerWidth > 960) closeNav();
      });
    }

    var adminSide = document.getElementById('adminSide');
    var adminMenuBtn = document.querySelector('[data-admin-menu]');
    function closeAdmin() {
      if (!adminSide) return;
      adminSide.classList.remove('is-open');
      document.body.classList.remove('admin-menu-open');
      if (adminMenuBtn) adminMenuBtn.setAttribute('aria-expanded', 'false');
    }
    if (adminSide && adminMenuBtn) {
      adminMenuBtn.addEventListener('click', function (event) {
        event.stopPropagation();
        var open = adminSide.classList.toggle('is-open');
        document.body.classList.toggle('admin-menu-open', open);
        adminMenuBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      });
      adminSide.addEventListener('click', function (event) {
        if (event.target && event.target.closest('a')) closeAdmin();
      });
      document.addEventListener('click', function (event) {
        if (!adminSide.classList.contains('is-open')) return;
        if (adminSide.contains(event.target) || adminMenuBtn.contains(event.target)) return;
        closeAdmin();
      });
      window.addEventListener('resize', function () {
        if (window.innerWidth > 1100) closeAdmin();
      });
    }

    document.addEventListener('click', function (event) {
      var target = event.target;
      if (!target || !target.closest) return;
      var copyBtn = target.closest('[data-copy], [data-copy-target]');
      if (copyBtn) {
        event.preventDefault();
        copyFromTrigger(copyBtn);
        return;
      }
      var dismiss = target.closest('[data-dismiss-alert]');
      if (dismiss) {
        var alert = dismiss.closest('.alert');
        if (alert && alert.parentNode) alert.parentNode.removeChild(alert);
      }
    });

    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') {
        closeNav();
        closeAdmin();
      }
    });

    // Плавное появление блоков (контент виден и без JS: классы добавляются скриптом).
    var revealNodes = document.querySelectorAll('.reveal');
    if (revealNodes.length) {
      var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      // В фоновой вкладке/предрендере нет смысла прятать блоки — покажем контент без анимации.
      var canAnimate = !document.hidden && window.innerHeight > 100;
      if (!reduce && canAnimate) {
        var pendingReveal = [];
        var revealTicking = false;
        var revealNow = function () {
          revealTicking = false;
          var limit = window.innerHeight * 0.95;
          var left = [];
          pendingReveal.forEach(function (node) {
            // Показываем всё, что уже вошло в экран или осталось выше него (например, при переходе по якорю).
            if (node.getBoundingClientRect().top < limit) {
              node.classList.add('is-visible');
            } else {
              left.push(node);
            }
          });
          pendingReveal = left;
          if (!left.length) {
            window.removeEventListener('scroll', onRevealScroll);
            window.removeEventListener('resize', onRevealScroll);
          }
        };
        var onRevealScroll = function () {
          if (!revealTicking) {
            revealTicking = true;
            window.setTimeout(revealNow, 16);
          }
        };
        Array.prototype.forEach.call(revealNodes, function (node, index) {
          var rect = node.getBoundingClientRect();
          if (rect.top < window.innerHeight * 0.95) {
            // Уже в первом экране — показываем сразу, без «прыжка».
            node.classList.add('reveal-init', 'is-visible');
            return;
          }
          node.classList.add('reveal-init');
          node.style.transitionDelay = Math.min(index % 4, 3) * 60 + 'ms';
          pendingReveal.push(node);
        });
        if (pendingReveal.length) {
          window.addEventListener('scroll', onRevealScroll, { passive: true });
          window.addEventListener('resize', onRevealScroll);
          document.addEventListener('visibilitychange', function () {
            if (!document.hidden) { onRevealScroll(); }
          });
        }
      }
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initUI);
  } else {
    initUI();
  }

  window.Shadow = {
    tg: { available: !!tg, ready: !!(tg && tg.ready), initData: initData, user: tgUser, startParam: startParam, linkedOrderToken: linkedOrderToken },
    csrf: csrf,
    api: api,
    toast: toast,
    copy: copyText,
    formatNumber: formatNumber,
    formatAmount: formatAmount,
    formatRate: formatRate,
    formatDateTime: formatDateTime
  };
})();
