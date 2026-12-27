/* Чат поддержки Mini App: сообщения остаются внутри приложения. */
(function () {
  'use strict';

  var Shadow = window.Shadow || {};
  var panel = document.querySelector('[data-support-panel]');
  if (!panel || !Shadow.api) return;

  var threadEl = panel.querySelector('[data-support-thread]');
  var form = panel.querySelector('[data-support-form]');
  var input = panel.querySelector('[data-support-input]');
  var lastId = 0;
  var pollTimer = null;
  var open = false;

  function setUnread(flag) {
    Array.prototype.forEach.call(document.querySelectorAll('[data-support-unread]'), function (node) {
      node.hidden = !flag;
    });
  }

  function renderMessages(messages, replace) {
    if (!threadEl) return;
    if (replace) threadEl.innerHTML = '';
    (messages || []).forEach(function (msg) {
      if (msg.id <= lastId && !replace) return;
      lastId = Math.max(lastId, msg.id);
      var item = document.createElement('div');
      item.className = 'support-msg support-msg-' + (msg.sender === 'admin' ? 'admin' : 'user');
      var text = document.createElement('p');
      text.textContent = msg.body;
      var time = document.createElement('time');
      time.textContent = Shadow.formatDateTime ? Shadow.formatDateTime(msg.created_at) : '';
      item.appendChild(text);
      item.appendChild(time);
      threadEl.appendChild(item);
    });
    threadEl.scrollTop = threadEl.scrollHeight;
    if (!(messages || []).length && replace) {
      var empty = document.createElement('p');
      empty.className = 'support-empty';
      empty.textContent = 'Напишите вопрос — оператор ответит в этом чате.';
      threadEl.appendChild(empty);
    }
  }

  function load(replace) {
    var url = '/api/support' + (!replace && lastId ? ('?after=' + lastId) : '');
    return Shadow.api(url).then(function (data) {
      var messages = (data && data.messages) || [];
      if (replace) lastId = 0;
      renderMessages(messages, replace);
      var unread = messages.some(function (m) { return m.sender === 'admin'; }) && !open;
      if (data && data.thread && data.thread.unread_user) unread = !open;
      setUnread(!!(data && data.thread && data.thread.unread_user) && !open);
      return data;
    }).catch(function () { /* тихо */ });
  }

  function openPanel() {
    open = true;
    panel.hidden = false;
    document.body.classList.add('support-open');
    load(true);
    window.clearInterval(pollTimer);
    pollTimer = window.setInterval(function () { if (open) load(false); }, 4000);
    if (input) input.focus();
  }

  function closePanel() {
    open = false;
    panel.hidden = true;
    document.body.classList.remove('support-open');
    window.clearInterval(pollTimer);
  }

  document.addEventListener('click', function (event) {
    var target = event.target;
    if (!target || !target.closest) return;
    if (target.closest('[data-support-open]')) {
      event.preventDefault();
      openPanel();
    }
    if (target.closest('[data-support-close]') || target === panel) closePanel();
  });

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && open) closePanel();
  });

  if (form) {
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      var body = input ? input.value.trim() : '';
      if (!body) return;
      var btn = form.querySelector('button[type="submit"]');
      if (btn) btn.disabled = true;
      Shadow.api('/api/support', { method: 'POST', json: { body: body } }).then(function (data) {
        if (input) input.value = '';
        lastId = 0;
        renderMessages((data && data.messages) || [], true);
      }).catch(function (err) {
        if (Shadow.toast) Shadow.toast(err.message || 'Не удалось отправить сообщение', 'error');
      }).then(function () {
        if (btn) btn.disabled = false;
      });
    });
  }

  load(true);
  window.setInterval(function () { if (!open) load(true); }, 20000);
})();
