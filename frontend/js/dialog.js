(() => {
  let dialog;
  let resolver = null;
  let previousFocus = null;
  let dismissible = true;
  let closingTimer = null;

  function create(tag, className = '', text = '') {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text) element.textContent = text;
    return element;
  }

  function finish(result) {
    if (!resolver || !dialog || dialog.dataset.state === 'closing') return;
    const settle = resolver;
    resolver = null;
    dialog.dataset.state = 'closing';
    closingTimer = window.setTimeout(() => {
      dialog.close?.();
      dialog.removeAttribute('data-state');
      previousFocus?.focus?.();
      previousFocus = null;
      closingTimer = null;
      settle(Boolean(result));
    }, 180);
  }

  function ensureDialog() {
    if (dialog) return dialog;
    dialog = create('dialog', 'smartcargo-dialog');
    dialog.setAttribute('aria-modal', 'true');
    dialog.setAttribute('aria-labelledby', 'smartcargo-dialog-title');
    dialog.setAttribute('aria-describedby', 'smartcargo-dialog-message');

    const panel = create('section', 'smartcargo-dialog-panel');
    const heading = create('div', 'smartcargo-dialog-heading');
    const icon = create('span', 'smartcargo-dialog-icon');
    icon.setAttribute('aria-hidden', 'true');
    const title = create('h2', 'smartcargo-dialog-title');
    title.id = 'smartcargo-dialog-title';
    heading.append(icon, title);
    const message = create('p', 'smartcargo-dialog-message');
    message.id = 'smartcargo-dialog-message';
    const details = create('ul', 'smartcargo-dialog-details');
    const actions = create('div', 'smartcargo-dialog-actions');
    const cancel = create('button', 'btn btn-outline-secondary smartcargo-dialog-cancel');
    cancel.type = 'button';
    const confirm = create('button', 'btn btn-primary smartcargo-dialog-confirm');
    confirm.type = 'button';
    actions.append(cancel, confirm);
    panel.append(heading, message, details, actions);
    dialog.append(panel);
    document.body.append(dialog);

    dialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      if (dismissible) finish(false);
    });
    dialog.addEventListener('click', (event) => {
      if (event.target === dialog && dismissible) finish(false);
    });
    cancel.addEventListener('click', () => finish(false));
    confirm.addEventListener('click', () => finish(true));
    dialog._parts = { icon, title, message, details, actions, cancel, confirm };
    return dialog;
  }

  function open(options = {}) {
    const root = ensureDialog();
    if (resolver || root.open) return Promise.resolve(false);
    const parts = root._parts;
    const tone = ['info', 'warning', 'danger', 'success'].includes(options.tone) ? options.tone : 'info';
    root.dataset.tone = tone;
    root.dataset.state = 'opening';
    parts.icon.textContent = ({ info: 'i', warning: '!', danger: '!', success: '✓' })[tone];
    parts.title.textContent = String(options.title || 'SmartCargo AI');
    parts.message.textContent = String(options.message || '');
    parts.details.replaceChildren(...(Array.isArray(options.details) ? options.details : [])
      .map((item) => create('li', '', String(item))));
    parts.details.hidden = parts.details.children.length === 0;
    dismissible = options.dismissible !== false;
    parts.cancel.hidden = options.showCancel === false;
    parts.cancel.textContent = String(options.cancelLabel || 'Cancel');
    parts.confirm.textContent = String(options.confirmLabel || (options.showCancel === false ? 'Close' : 'Continue'));
    parts.confirm.dataset.danger = String(tone === 'danger');
    previousFocus = document.activeElement;

    return new Promise((resolve) => {
      resolver = resolve;
      root.showModal();
      const animate = () => {
        if (root.open && root.dataset.state === 'opening') root.dataset.state = 'open';
      };
      if (typeof window.requestAnimationFrame === 'function') window.requestAnimationFrame(animate);
      else window.setTimeout(animate, 0);
      parts.cancel.hidden ? parts.confirm.focus() : parts.cancel.focus();
    });
  }

  window.SmartCargoDialog = {
    open,
    confirm(options = {}) { return open({ ...options, showCancel: true }); },
    alert(options = {}) { return open({ ...options, showCancel: false, dismissible: true }); },
    close() { finish(false); },
  };
})();
