/* ShadowEchange — создание заявки и страница заявки (Mini App и сайт). */
(function () {
  'use strict';

  var Shadow = window.Shadow || {};
  var cfg = window.__SHADOW__ || {};

  function fmtNumber(value, decimals, opts) {
    if (Shadow.formatNumber) return Shadow.formatNumber(value, decimals, opts);
    var n = Number(String(value).replace(',', '.'));
    return isFinite(n) ? n.toFixed(decimals).replace('.', ',') : '—';
  }

  function fmtAmount(value, code, opts) {
    if (Shadow.formatAmount) return Shadow.formatAmount(value, code, opts);
    return fmtNumber(value, 2) + ' ' + code;
  }

  function rateLine(value, asset, fiat) {
    if (Shadow.formatRate) return Shadow.formatRate(value, asset, fiat);
    var info = (cfg.fiats && cfg.fiats[fiat]) || {};
    return '1 ' + asset + ' = ' + fmtNumber(value, 4) + ' ' + (info.symbol || fiat);
  }

  function clearNode(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  /* ======================================================================
     СОЗДАНИЕ ЗАЯВКИ
     ====================================================================== */
  function initCreate(form) {
    var prefill = Object.assign(
      { direction: 'sell', asset: 'USDT', fiat: '', amount: '100', network: 'TRC20', receive_asset: 'BTC', receive_network: 'Bitcoin' },
      window.__PREFILL__ || {}
    );
    var $ = function (sel) { return form.querySelector(sel); };
    var $$ = function (sel) { return Array.prototype.slice.call(form.querySelectorAll(sel)); };
    var directionInput = $('[data-direction-input]');
    var dirButtons = $$('[data-direction-btn]');
    var amountInput = $('[data-amount-input]');
    var pairRow = $('[data-pair-row]');
    var pairChips = $('[data-pair-chips]');
    var popularSwaps = [
      ['USDT', 'BTC'], ['USDT', 'ETH'], ['USDT', 'GRAM'], ['USDT', 'SOL'],
      ['USDT', 'BNB'], ['BTC', 'USDT'], ['ETH', 'USDT'], ['BTC', 'ETH']
    ];
    var bankSelects = $$('[data-bank-fiat]');
    var sellPanels = $$('[data-sell-only]');
    var buyPanels = $$('[data-buy-only]');
    var swapPanels = $$('[data-swap-only]');
    var submitBtn = $('[data-create-submit]');
    var submitLabel = $('[data-create-submit-label]');
    var createError = $('[data-create-error]');
    var quoteError = $('[data-quote-error]');
    var picker = document.querySelector('[data-picker-sheet]');
    var pickerList = document.querySelector('[data-picker-list]');
    var pickerSearch = document.querySelector('[data-picker-search]');
    var pickerSide = 'send';
    var isQuoteStep = form.getAttribute('data-order-step') === 'quote';

    var state = {
      direction: ['sell', 'buy', 'swap'].indexOf(prefill.direction) !== -1 ? prefill.direction : 'sell',
      asset: prefill.asset || 'USDT',
      fiat: prefill.fiat || '',
      network: prefill.network || 'TRC20',
      receive_asset: prefill.receive_asset || 'BTC',
      receive_network: prefill.receive_network || 'Bitcoin',
      amount: String(prefill.amount || '100')
    };
    if (state.receive_asset === state.asset) state.receive_asset = state.asset === 'BTC' ? 'ETH' : 'BTC';
    var amounts = { sell: '100', buy: '10000', swap: '100' };
    amounts[state.direction] = state.amount;
    var quoteSeq = 0;
    var quoteTimer = null;
    var liveTimer = null;
    var lockTimer = null;
    var lockUntil = 0;
    var lastQuote = null;
    var submitting = false;
    var quoteTtlMin = Number((cfg.site && cfg.site.quote_ttl) || 15);

    function cryptoInfo(code) {
      return (cfg.crypto && cfg.crypto[code]) || { name: code, symbol: code, color: '#9EFF42', networks: [] };
    }
    function fiatInfo(code) {
      return (cfg.fiats && cfg.fiats[code]) || { name: code, symbol: code };
    }
    function showFieldError(field, message) {
      var node = form.querySelector('[data-error-for="' + field + '"]');
      if (!node) return null;
      node.textContent = message;
      node.hidden = false;
      return node;
    }
    function clearErrors() {
      $$('[data-error-for]').forEach(function (node) { node.textContent = ''; node.hidden = true; });
      if (createError) { createError.textContent = ''; createError.hidden = true; }
    }
    function setQuoteError(message) {
      if (!quoteError) return;
      quoteError.textContent = message || '';
      quoteError.hidden = !message;
    }
    function setBusy(busy) {
      submitting = busy;
      if (!submitBtn) return;
      if (!submitBtn.dataset.originalHtml) submitBtn.dataset.originalHtml = submitBtn.innerHTML;
      submitBtn.disabled = busy;
      if (busy && submitLabel) submitLabel.textContent = isQuoteStep ? 'Переходим…' : 'Создаём заявку…';
      else {
        submitBtn.innerHTML = submitBtn.dataset.originalHtml;
        submitLabel = $('[data-create-submit-label]');
        paintSubmit();
      }
    }
    function submitText() {
      if (isQuoteStep) return 'Обменять';
      if (state.direction === 'buy') return 'Купить сейчас';
      if (state.direction === 'swap') return 'Обменять сейчас';
      return 'Продать сейчас';
    }
    function paintSubmit() {
      if (submitLabel) submitLabel.textContent = submitText();
    }
    function sendCode() {
      return state.direction === 'buy' ? state.fiat : state.asset;
    }
    function receiveCode() {
      if (state.direction === 'sell') return state.fiat;
      if (state.direction === 'swap') return state.receive_asset;
      return state.asset;
    }
    function renderNets(side) {
      var row = $(side === 'send' ? '[data-send-net-row]' : '[data-receive-net-row]');
      if (!row) return;
      var show = (side === 'send' && state.direction !== 'buy') || (side === 'receive' && state.direction !== 'sell');
      row.hidden = !show;
      if (!show) return;
      var asset = side === 'send' ? state.asset : (state.direction === 'swap' ? state.receive_asset : state.asset);
      var current = side === 'send' ? state.network : (state.direction === 'swap' ? state.receive_network : state.network);
      var networks = cryptoInfo(asset).networks || [];
      var allowed = networks.map(function (n) { return n.code; });
      if (allowed.indexOf(current) === -1) current = allowed[0] || '';
      if (side === 'send' || state.direction !== 'swap') state.network = current;
      if (side === 'receive' && state.direction === 'swap') state.receive_network = current;
      row.innerHTML = '';
      networks.forEach(function (n) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'net-chip' + (n.code === current ? ' is-active' : '');
        btn.setAttribute('data-net-chip', side);
        btn.setAttribute('data-net', n.code);
        btn.textContent = n.label;
        row.appendChild(btn);
      });
    }
    function syncHidden() {
      if (directionInput) directionInput.value = state.direction;
      var assetInput = $('[data-asset-input]'); if (assetInput) assetInput.value = state.asset;
      var netInput = $('[data-network-input]'); if (netInput) netInput.value = state.network;
      var fiatInput = $('[data-fiat-input]'); if (fiatInput) fiatInput.value = state.fiat;
      var recvAsset = $('[data-receive-asset-input]'); if (recvAsset) recvAsset.value = state.receive_asset;
      var recvNet = $('[data-receive-network-input]'); if (recvNet) recvNet.value = state.receive_network;
    }
    function currentNet(side) {
      if (side === 'send') return state.direction === 'buy' ? '' : state.network;
      if (state.direction === 'sell') return '';
      if (state.direction === 'swap') return state.receive_network;
      return state.network;
    }
    function netLabel(asset, net) {
      var networks = cryptoInfo(asset).networks || [];
      for (var i = 0; i < networks.length; i++) {
        if (networks[i].code === net) return networks[i].label || net;
      }
      return net || 'Список';
    }
    function paintPick(side) {
      var code = side === 'send' ? sendCode() : receiveCode();
      var icon = $('[data-pick-icon="' + side + '"]');
      var label = $('[data-pick-code="' + side + '"]');
      var btn = form.querySelector('[data-pick="' + side + '"]');
      var isFiat = (side === 'send' && state.direction === 'buy') || (side === 'receive' && state.direction === 'sell');
      var empty = isFiat && !code;
      if (label) label.textContent = empty ? 'Валюта' : code;
      if (btn) btn.classList.toggle('is-empty', !!empty);
      if (!icon) return;
      if (empty) {
        icon.textContent = '?';
        icon.classList.add('asset-icon-fiat');
        icon.style.removeProperty('--c');
      } else if (isFiat) {
        icon.textContent = fiatInfo(code).symbol || code;
        icon.classList.add('asset-icon-fiat');
        icon.style.removeProperty('--c');
      } else {
        var info = cryptoInfo(code);
        icon.textContent = info.symbol || code;
        icon.classList.remove('asset-icon-fiat');
        icon.style.setProperty('--c', info.color || '#9EFF42');
      }
    }
    function rebuildBanks(keepValue) {
      var banks = fiatInfo(state.fiat).banks || [];
      bankSelects.forEach(function (sel) {
        var current = keepValue ? sel.value : '';
        sel.innerHTML = '';
        var placeholder = document.createElement('option');
        placeholder.value = '';
        placeholder.textContent = 'Выберите банк';
        sel.appendChild(placeholder);
        banks.forEach(function (bank) {
          var opt = document.createElement('option');
          opt.value = bank;
          opt.textContent = bank;
          sel.appendChild(opt);
        });
        sel.value = banks.indexOf(current) !== -1 ? current : '';
      });
    }
    function sideIsFiat(side) {
      return (side === 'send' && state.direction === 'buy') || (side === 'receive' && state.direction === 'sell');
    }
    function selectedCode(side) {
      return side === 'send' ? sendCode() : receiveCode();
    }
    function applyChoice(side, code, fiat) {
      if (fiat) state.fiat = code;
      else if (side === 'send' || state.direction !== 'swap') state.asset = code;
      else state.receive_asset = code;
      if (state.direction === 'swap' && state.asset === state.receive_asset) {
        state.receive_asset = state.asset === 'BTC' ? 'ETH' : 'BTC';
      }
      applyDirection(true);
      scheduleQuote(0);
    }
    function renderPairs() {
      if (pairRow) pairRow.hidden = state.direction !== 'swap';
      if (!pairChips) return;
      pairChips.innerHTML = '';
      if (state.direction !== 'swap') return;
      popularSwaps.forEach(function (pair) {
        if (!cfg.crypto || !cfg.crypto[pair[0]] || !cfg.crypto[pair[1]]) return;
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'pair-chip' + (state.asset === pair[0] && state.receive_asset === pair[1] ? ' is-active' : '');
        btn.textContent = pair[0] + ' → ' + pair[1];
        btn.addEventListener('click', function () {
          state.asset = pair[0];
          state.receive_asset = pair[1];
          state.network = (cryptoInfo(state.asset).networks[0] || {}).code || state.network;
          state.receive_network = (cryptoInfo(state.receive_asset).networks[0] || {}).code || state.receive_network;
          applyDirection(true);
          scheduleQuote(0);
        });
        pairChips.appendChild(btn);
      });
    }
    function applyDirection(keepAmount) {
      dirButtons.forEach(function (btn) {
        var active = btn.getAttribute('data-direction-btn') === state.direction;
        btn.classList.toggle('is-active', active);
      });
      sellPanels.forEach(function (p) { p.hidden = state.direction !== 'sell'; });
      buyPanels.forEach(function (p) { p.hidden = state.direction !== 'buy'; });
      swapPanels.forEach(function (p) { p.hidden = state.direction !== 'swap'; });
      if (!keepAmount) {
        state.amount = amounts[state.direction];
        if (amountInput) amountInput.value = state.amount;
      }
      paintPick('send');
      paintPick('receive');
      renderPairs();
      renderNets('send');
      renderNets('receive');
      rebuildBanks(true);
      syncHidden();
      paintSubmit();
      var hint = $('[data-wallet-hint]');
      if (hint) hint.textContent = ((cfg.walletHints && cfg.walletHints[state.network]) || '') + ' Сеть: ' + state.network + '.';
      var swapHint = $('[data-swap-wallet-hint]');
      if (swapHint) swapHint.textContent = ((cfg.walletHints && cfg.walletHints[state.receive_network]) || '') + ' Сеть: ' + state.receive_network + '.';
    }
    function quoteUnavailable() {
      lastQuote = null;
      lockUntil = 0;
      ['[data-quote-send]', '[data-quote-receive]', '[data-quote-rate]'].forEach(function (sel) {
        var node = $(sel); if (node) node.textContent = '—';
      });
      paintLockClock();
    }
    function jumpNode(node, text) {
      if (!node) return;
      node.textContent = text;
      node.classList.remove('is-jump');
      void node.offsetWidth;
      node.classList.add('is-jump');
    }
    function fmtLock(ms) {
      var sec = Math.max(0, Math.ceil(ms / 1000));
      var m = Math.floor(sec / 60);
      var s = sec % 60;
      return (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s;
    }
    function paintLockClock() {
      var node = $('[data-quote-lock]');
      if (!node) return;
      if (!lockUntil) {
        node.textContent = fmtLock(quoteTtlMin * 60 * 1000);
        return;
      }
      var left = lockUntil - Date.now();
      node.textContent = fmtLock(left);
      if (left <= 0) {
        lockUntil = Date.now() + quoteTtlMin * 60 * 1000;
        requestQuote(true);
      }
    }
    function startLockClock() {
      lockUntil = Date.now() + quoteTtlMin * 60 * 1000;
      paintLockClock();
    }
    function renderQuote(quote, resetLock) {
      lastQuote = quote;
      var sendStr = fmtAmount(quote.amount_send, quote.send_code);
      var receiveStr = fmtAmount(quote.amount_receive, quote.receive_code);
      var rateStr = rateLine(quote.customer_rate, quote.asset, quote.direction === 'swap' ? quote.receive_asset : quote.fiat);
      var qSend = $('[data-quote-send]'); if (qSend) qSend.textContent = sendStr;
      jumpNode($('[data-quote-receive]'), receiveStr);
      jumpNode($('[data-quote-rate]'), rateStr);
      if (resetLock || !lockUntil) startLockClock();
    }
    function normalizedAmount(raw) {
      return String(raw || '').trim().replace(/\s+/g, '').replace(',', '.');
    }
    function requestQuote(resetLock) {
      var requestSeq = ++quoteSeq;
      if (state.direction !== 'swap' && !state.fiat) {
        quoteUnavailable();
        setQuoteError('');
        return;
      }
      var raw = normalizedAmount(state.amount);
      if (!raw) { setQuoteError(''); quoteUnavailable(); return; }
      var num = Number(raw);
      if (!isFinite(num) || num <= 0) {
        quoteUnavailable();
        setQuoteError(num <= 0 ? 'Укажите сумму больше нуля.' : 'Введите сумму цифрами.');
        return;
      }
      setQuoteError('');
      Shadow.api('/api/quote', {
        method: 'POST',
        json: {
          direction: state.direction, asset: state.asset, fiat: state.fiat,
          amount: raw, receive_asset: state.receive_asset
        }
      }).then(function (data) {
        if (requestSeq !== quoteSeq) return;
        if (!data || !data.quote) throw new Error('Не удалось рассчитать курс.');
        renderQuote(data.quote, resetLock);
      }).catch(function (err) {
        if (requestSeq !== quoteSeq) return;
        quoteUnavailable();
        setQuoteError(err.message || 'Не удалось рассчитать курс.');
      });
    }
    function scheduleQuote(delay) {
      window.clearTimeout(quoteTimer);
      quoteTimer = window.setTimeout(function () { requestQuote(true); }, delay === undefined ? 280 : delay);
    }
    function openPicker(side) {
      pickerSide = side;
      if (!picker || !pickerList) return;
      picker.hidden = false;
      document.body.classList.add('picker-open');
      if (pickerSearch) {
        pickerSearch.value = '';
        pickerSearch.focus();
      }
      var title = document.querySelector('[data-picker-title]');
      if (title) title.textContent = sideIsFiat(side) ? 'Выберите валюту' : 'Выберите криптовалюту';
      fillPicker('');
    }
    function closePicker() {
      if (!picker) return;
      picker.hidden = true;
      document.body.classList.remove('picker-open');
    }
    function fillPicker(query) {
      if (!pickerList) return;
      query = String(query || '').trim().toLowerCase();
      pickerList.innerHTML = '';
      var wantFiat = (pickerSide === 'send' && state.direction === 'buy') || (pickerSide === 'receive' && state.direction === 'sell');
      var items = [];
      if (wantFiat) {
        Object.keys(cfg.fiats || {}).forEach(function (code) {
          var info = cfg.fiats[code];
          items.push({ code: code, name: info.name, symbol: info.symbol, fiat: true });
        });
      } else {
        Object.keys(cfg.crypto || {}).forEach(function (code) {
          if (state.direction === 'swap') {
            if (pickerSide === 'send' && code === state.receive_asset) return;
            if (pickerSide === 'receive' && code === state.asset) return;
          }
          var info = cfg.crypto[code];
          items.push({ code: code, name: info.name, symbol: info.symbol, color: info.color, fiat: false });
        });
      }
      items.filter(function (item) {
        return !query || item.code.toLowerCase().indexOf(query) !== -1 || String(item.name).toLowerCase().indexOf(query) !== -1;
      }).forEach(function (item) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'picker-item' + (item.code === selectedCode(pickerSide) ? ' is-active' : '');
        btn.innerHTML = '<span class="asset-icon' + (item.fiat ? ' asset-icon-fiat' : '') + '"' +
          (item.fiat ? '' : ' style="--c:' + (item.color || '#9EFF42') + '"') + '>' + (item.symbol || item.code) +
          '</span><span><strong>' + item.code + '</strong><small>' + item.name + '</small></span>';
        btn.addEventListener('click', function () {
          closePicker();
          applyChoice(pickerSide, item.code, item.fiat);
        });
        pickerList.appendChild(btn);
      });
    }

    dirButtons.forEach(function (btn) {
      btn.addEventListener('click', function () {
        var next = btn.getAttribute('data-direction-btn');
        if (next === state.direction) return;
        amounts[state.direction] = state.amount;
        state.direction = next;
        clearErrors();
        applyDirection(false);
        scheduleQuote(0);
      });
    });
    var flip = $('[data-flip-direction]');
    if (flip) {
      flip.addEventListener('click', function () {
        amounts[state.direction] = state.amount;
        if (state.direction === 'sell') state.direction = 'buy';
        else if (state.direction === 'buy') state.direction = 'sell';
        else {
          var tmp = state.asset; state.asset = state.receive_asset; state.receive_asset = tmp;
          var tmpN = state.network; state.network = state.receive_network; state.receive_network = tmpN;
        }
        applyDirection(false);
        scheduleQuote(0);
      });
    }
    $$('[data-pick]').forEach(function (btn) {
      btn.addEventListener('click', function () { openPicker(btn.getAttribute('data-pick')); });
    });
    form.addEventListener('click', function (event) {
      var chip = event.target && event.target.closest && event.target.closest('[data-net-chip]');
      if (!chip) return;
      var side = chip.getAttribute('data-net-chip');
      var net = chip.getAttribute('data-net');
      if (side === 'receive' && state.direction === 'swap') state.receive_network = net;
      else state.network = net;
      applyDirection(true);
    });
    if (amountInput) {
      amountInput.addEventListener('input', function () {
        amountInput.value = amountInput.value.replace(/[^\d.,\s]/g, '');
        state.amount = amountInput.value;
        amounts[state.direction] = state.amount;
        scheduleQuote(280);
      });
    }
    if (pickerSearch) pickerSearch.addEventListener('input', function () { fillPicker(pickerSearch.value); });
    document.addEventListener('click', function (event) {
      if (event.target && event.target.closest && event.target.closest('[data-picker-close]')) closePicker();
      if (event.target === picker) closePicker();
    });

    var tgUser = Shadow.tg && Shadow.tg.user;
    if (tgUser) {
      var nameInput = form.querySelector('#customer_name');
      var tgInput = form.querySelector('#contact_telegram');
      if (nameInput && !nameInput.value) nameInput.value = [tgUser.first_name, tgUser.last_name].filter(Boolean).join(' ');
      if (tgInput && !tgInput.value && tgUser.username) tgInput.value = tgUser.username;
    }

    form.addEventListener('submit', function (event) {
      event.preventDefault();
      if (submitting) return;
      clearErrors();
      var firstInvalid = null;
      if (!isQuoteStep) {
        [['accept_terms', 'Необходимо принять условия обмена.'], ['accept_rules', 'Необходимо принять правила обмена.']].forEach(function (item) {
          var input = form.querySelector('[name="' + item[0] + '"]');
          if (input && !input.checked) {
            var errNode = showFieldError(item[0], item[1]);
            if (!firstInvalid) firstInvalid = errNode || input;
          }
        });
        var nameInput = form.querySelector('[name="customer_name"]');
        if (nameInput && nameInput.value.trim() && nameInput.value.trim().length < 2) {
          var nameErr = showFieldError('customer_name', 'Если указываете имя, нужно минимум 2 символа.');
          if (!firstInvalid) firstInvalid = nameErr || nameInput;
        }
      }
      if (state.direction !== 'swap' && !state.fiat) {
        var fiatErr = showFieldError('fiat', 'Выберите валюту.');
        setQuoteError('Выберите валюту.');
        if (!firstInvalid) firstInvalid = fiatErr || quoteError;
      }
      if (!lastQuote && !firstInvalid) {
        setQuoteError('Дождитесь расчёта курса или исправьте сумму.');
        if (!firstInvalid) firstInvalid = quoteError;
      }
      if (firstInvalid) {
        if (firstInvalid.scrollIntoView) firstInvalid.scrollIntoView({ behavior: 'smooth', block: 'center' });
        return;
      }
      if (isQuoteStep) {
        var qs = new URLSearchParams({
          direction: state.direction,
          asset: state.asset,
          network: state.network,
          fiat: state.fiat || '',
          receive_asset: state.receive_asset,
          receive_network: state.receive_network,
          amount: String(amountInput ? amountInput.value : state.amount).trim()
        });
        window.location.href = '/order/new?' + qs.toString();
        return;
      }
      var fd = new FormData(form);
      var payload = {};
      fd.forEach(function (value, key) { payload[key] = value; });
      payload.direction = state.direction;
      payload.asset = state.asset;
      payload.network = state.network;
      payload.fiat = state.fiat;
      payload.receive_asset = state.receive_asset;
      payload.receive_network = state.receive_network;
      payload.amount = String(amountInput ? amountInput.value : state.amount).trim();
      if (state.direction === 'swap') {
        var swapWallet = form.querySelector('[data-wallet-swap]');
        payload.payout_wallet = swapWallet ? swapWallet.value.trim() : '';
      }
      setBusy(true);
      Shadow.api(form.getAttribute('data-endpoint') || '/api/orders', { method: 'POST', json: payload }).then(function (data) {
        if (!data || !data.token) throw new Error('Заявка создана, но сервер не вернул ссылку.');
        window.location.href = '/order/' + encodeURIComponent(data.token);
      }).catch(function (err) {
        setBusy(false);
        var field = err.field || '';
        var node = field ? showFieldError(field, err.message) : null;
        if (field === 'amount') setQuoteError(err.message);
        if (!node && createError) {
          createError.textContent = err.message || 'Не удалось создать заявку.';
          createError.hidden = false;
        }
        if (Shadow.toast) Shadow.toast(err.message || 'Не удалось создать заявку', 'error');
      });
    });

    applyDirection(true);
    if (amountInput) amountInput.value = state.amount;
    scheduleQuote(60);
    window.clearInterval(liveTimer);
    liveTimer = window.setInterval(function () { requestQuote(false); }, 8000);
    window.clearInterval(lockTimer);
    lockTimer = window.setInterval(paintLockClock, 250);
  }

  /* ======================================================================
     СТРАНИЦА ЗАЯВКИ
     ====================================================================== */
  function initOrder(root) {
    var token = root.getAttribute('data-token') || '';
    var order = window.__ORDER__ || {};
    var $ = function (sel) { return root.querySelector(sel); };
    var $$ = function (sel) { return Array.prototype.slice.call(root.querySelectorAll(sel)); };
    var stopped = false;

    function signature(o) {
      if (!o) return '';
      var events = Array.isArray(o.events) ? o.events : [];
      return JSON.stringify([
        o.status, !!o.is_expired, o.quote_expires_at, o.deposit_address,
        o.payment_bank, o.payment_recipient, o.payment_details, o.payment_amount, o.payment_note,
        o.tx_hash, o.proof_submitted_at, o.payout_wallet, o.payout_reference, o.payout_tx_hash,
        o.client_note, o.reject_reason, o.completed_at, events.length,
        events.length ? events[events.length - 1].created_at : ''
      ]);
    }
    var initialSignature = signature(order);
    var terminal = ['completed', 'rejected', 'cancelled'].indexOf(order.status || root.getAttribute('data-status')) !== -1;

    /* ---- Таймер фиксации курса ---- */
    var timer = $('[data-quote-timer]');
    if (timer) {
      var expires = new Date(timer.getAttribute('data-expires') || order.quote_expires_at || '');
      var remainingEl = timer.querySelector('[data-quote-remaining]');
      var expiredPanel = $('[data-expired-panel]');
      var tick = function () {
        var ms = expires.getTime() - Date.now();
        if (!isFinite(ms)) return;
        if (ms <= 0) {
          if (remainingEl) remainingEl.textContent = 'срок истёк';
          timer.classList.add('is-expired');
          if (expiredPanel) expiredPanel.hidden = false;
          return;
        }
        var total = Math.floor(ms / 1000);
        var h = Math.floor(total / 3600);
        var m = Math.floor((total % 3600) / 60);
        var s = total % 60;
        var text = (h > 0 ? h + ':' : '') + (m < 10 && h > 0 ? '0' + m : m) + ':' + (s < 10 ? '0' + s : s);
        if (remainingEl) remainingEl.textContent = text;
        if (expiredPanel && order.is_expired) expiredPanel.hidden = false;
      };
      tick();
      window.setInterval(tick, 1000);
    }

    /* ---- Опрос статуса ---- */
    function poll() {
      if (stopped || terminal || document.hidden || !token) return;
      Shadow.api('/api/orders/' + encodeURIComponent(token)).then(function (data) {
        if (stopped) return;
        if (data && data.order && signature(data.order) !== initialSignature) {
          stopped = true;
          window.location.reload();
        }
      }).catch(function () { /* временные ошибки сети игнорируем, следующий опрос повторит */ });
    }
    if (!terminal) {
      window.setInterval(poll, 7000);
      document.addEventListener('visibilitychange', function () {
        if (!document.hidden) poll();
      });
    }

    /* ---- Обновление курса ---- */
    $$('[data-refresh-quote]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        if (btn.disabled) return;
        var endpoint = btn.getAttribute('data-endpoint');
        if (!endpoint) return;
        window.clearTimeout(quoteTimer);
        var original = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'Обновляем курс…';
        Shadow.api(endpoint, { method: 'POST' }).then(function () {
          stopped = true;
          window.location.reload();
        }).catch(function (err) {
          btn.disabled = false;
          btn.textContent = original;
          if (Shadow.toast) Shadow.toast(err.message || 'Не удалось обновить курс', 'error');
        });
      });
    });

    /* ---- Формы отправки хэша и подтверждения оплаты ---- */
    function formErrorNodes(form) {
      return Array.prototype.slice.call(form.querySelectorAll('[data-form-error]'));
    }

    function clearFormErrors(form) {
      formErrorNodes(form).forEach(function (node) {
        node.textContent = '';
        node.hidden = true;
      });
    }

    function showFormError(form, field, message) {
      var nodes = formErrorNodes(form);
      var target = null;
      if (field) {
        target = nodes.filter(function (n) { return n.getAttribute('data-form-error') === field; })[0] || null;
      }
      if (!target) {
        target = nodes.filter(function (n) { return n.getAttribute('data-form-error') === ''; })[0] || null;
      }
      if (!target) {
        if (Shadow.toast) Shadow.toast(message, 'error');
        return null;
      }
      target.textContent = message;
      target.hidden = false;
      return target;
    }

    function setButtonBusy(btn, busy, loadingText) {
      if (!btn) return;
      if (!btn.dataset.originalHtml) btn.dataset.originalHtml = btn.innerHTML;
      btn.disabled = busy;
      btn.classList.toggle('is-loading', busy);
      if (busy) {
        btn.textContent = loadingText || 'Отправляем…';
      } else {
        btn.innerHTML = btn.dataset.originalHtml;
      }
    }

    $$('[data-order-form]').forEach(function (form) {
      var kind = form.getAttribute('data-order-form');
      var submitBtn = form.querySelector('[data-submit-btn]');

      // Сброс ошибки поля при вводе.
      Array.prototype.forEach.call(form.querySelectorAll('input, select, textarea'), function (input) {
        ['input', 'change'].forEach(function (evt) {
          input.addEventListener(evt, function () {
            var name = input.getAttribute('name');
            if (!name) return;
            Array.prototype.forEach.call(form.querySelectorAll('[data-form-error]'), function (node) {
              if (node.getAttribute('data-form-error') === name) {
                node.hidden = true;
                node.textContent = '';
              }
            });
            var general = form.querySelector('[data-form-error=""]');
            if (general && !general.hidden) {
              general.hidden = true;
              general.textContent = '';
            }
          });
        });
      });

      form.addEventListener('submit', function (event) {
        event.preventDefault();
        if (form.dataset.busy === '1') return;
        clearFormErrors(form);

        if (kind === 'tx') {
          var hashInput = form.querySelector('[name="tx_hash"]');
          var hash = hashInput ? hashInput.value.trim() : '';
          if (!hash) {
            showFormError(form, '', 'Вставьте хэш транзакции (TxHash).');
            if (hashInput) hashInput.focus();
            return;
          }
          form.querySelectorAll('[name]').forEach(function (input) {
            if (input.name === 'tx_hash') input.value = hash;
          });
        }

        if (kind === 'proof') {
          var receiptInput = form.querySelector('input[type="file"][name="receipt"]');
          var file = receiptInput && receiptInput.files && receiptInput.files[0];
          if (!file) {
            var receiptErr = showFormError(form, 'receipt', 'Прикрепите чек или квитанцию об оплате.');
            if (receiptErr && receiptErr.scrollIntoView) receiptErr.scrollIntoView({ behavior: 'smooth', block: 'center' });
            return;
          }
          var maxMb = Number((cfg.site && cfg.site.max_receipt_mb) || 5);
          if (file.size > maxMb * 1024 * 1024) {
            var sizeErr = showFormError(form, 'receipt', 'Файл больше ' + maxMb + ' МБ. Загрузите чек меньшего размера.');
            if (sizeErr && sizeErr.scrollIntoView) sizeErr.scrollIntoView({ behavior: 'smooth', block: 'center' });
            return;
          }
        }

        var fd = new FormData(form);
        form.dataset.busy = '1';
        setButtonBusy(submitBtn, true, submitBtn ? submitBtn.getAttribute('data-loading-text') : '');

        Shadow.api(form.getAttribute('data-endpoint'), { method: 'POST', body: fd }).then(function () {
          stopped = true;
          window.location.reload();
        }).catch(function (err) {
          form.dataset.busy = '';
          setButtonBusy(submitBtn, false);
          var node = showFormError(form, err.field || '', err.message || 'Не удалось отправить данные.');
          if (node && node.scrollIntoView) node.scrollIntoView({ behavior: 'smooth', block: 'center' });
          if (Shadow.toast) Shadow.toast(err.message || 'Не удалось отправить данные', 'error');
        });
      });
    });

    /* ---- Файл чека: имя, размер, drag&drop ---- */
    $$('[data-file-input]').forEach(function (input) {
      var drop = input.closest('[data-file-drop]');
      var nameEl = drop ? drop.querySelector('[data-file-name]') : null;
      var defaultText = nameEl ? nameEl.textContent : '';
      function prettySize(bytes) {
        if (bytes < 1024) return bytes + ' Б';
        if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1).replace('.', ',') + ' КБ';
        return (bytes / (1024 * 1024)).toFixed(2).replace('.', ',') + ' МБ';
      }
      function refreshName() {
        var file = input.files && input.files[0];
        if (file) {
          if (nameEl) nameEl.textContent = file.name + ' · ' + prettySize(file.size);
          if (drop) drop.classList.add('has-file');
        } else {
          if (nameEl) nameEl.textContent = defaultText;
          if (drop) drop.classList.remove('has-file');
        }
      }
      input.addEventListener('change', function () {
        refreshName();
        var general = input.closest('form') && input.closest('form').querySelector('[data-form-error="receipt"]');
        if (general) { general.hidden = true; general.textContent = ''; }
      });
      if (drop) {
        ['dragenter', 'dragover'].forEach(function (evt) {
          drop.addEventListener(evt, function (event) {
            event.preventDefault();
            event.stopPropagation();
            drop.classList.add('is-dragover');
          });
        });
        ['dragleave', 'dragend'].forEach(function (evt) {
          drop.addEventListener(evt, function (event) {
            event.preventDefault();
            drop.classList.remove('is-dragover');
          });
        });
        drop.addEventListener('drop', function (event) {
          event.preventDefault();
          event.stopPropagation();
          drop.classList.remove('is-dragover');
          var files = event.dataTransfer && event.dataTransfer.files;
          if (files && files.length) {
            try {
              input.files = files;
              refreshName();
            } catch (err) {
              if (Shadow.toast) Shadow.toast('Не удалось принять файл. Выберите его кнопкой.', 'error');
            }
          }
        });
      }
    });

    /* ---- Отмена заявки ---- */
    var cancelBtn = $('[data-cancel-order]');
    if (cancelBtn) {
      cancelBtn.addEventListener('click', function () {
        if (cancelBtn.disabled) return;
        if (!window.confirm('Отменить заявку? Средства ещё не должны быть отправлены — после отправки отмена через сайт недоступна.')) return;
        var original = cancelBtn.textContent;
        cancelBtn.disabled = true;
        cancelBtn.textContent = 'Отменяем…';
        Shadow.api(cancelBtn.getAttribute('data-endpoint'), { method: 'POST' }).then(function () {
          stopped = true;
          window.location.reload();
        }).catch(function (err) {
          cancelBtn.disabled = false;
          cancelBtn.textContent = original;
          if (Shadow.toast) Shadow.toast(err.message || 'Не удалось отменить заявку', 'error');
        });
      });
    }
  }

  var createForm = document.querySelector('[data-order-create]');
  if (createForm) initCreate(createForm);
  var orderRoot = document.querySelector('[data-order-root]');
  if (orderRoot) initOrder(orderRoot);
})();
