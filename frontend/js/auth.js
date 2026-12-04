(() => {
  const themeToggle = document.getElementById('theme-toggle');
  const themeKey = 'smartcargo-ai-theme';

  function setTheme(theme) {
    const selected = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.dataset.theme = selected;
    themeToggle.setAttribute('aria-label', `Switch to ${selected === 'light' ? 'dark' : 'light'} theme`);
    themeToggle.setAttribute('aria-pressed', String(selected === 'dark'));
    try { localStorage.setItem(themeKey, selected); } catch (_) { /* Storage may be unavailable in private contexts. */ }
  }

  let savedTheme = 'light';
  try { savedTheme = localStorage.getItem(themeKey) || 'light'; } catch (_) { /* Keep the light default. */ }
  setTheme(savedTheme);
  themeToggle.addEventListener('click', () => {
    setTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light');
  });

  function activateTab(tab) {
    const name = tab.dataset.authTab;
    document.querySelectorAll('[data-auth-tab]').forEach((item) => {
      const active = item === tab;
      item.classList.toggle('is-active', active);
      item.setAttribute('aria-selected', String(active));
      item.tabIndex = active ? 0 : -1;
    });
    document.getElementById('signin-panel').hidden = name !== 'signin';
    document.getElementById('signup-panel').hidden = name !== 'signup';
  }

  document.querySelectorAll('[data-auth-tab]').forEach((tab) => {
    tab.addEventListener('click', () => activateTab(tab));
    tab.addEventListener('keydown', (event) => {
      if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
      event.preventDefault();
      const otherTab = [...document.querySelectorAll('[data-auth-tab]')].find((item) => item !== tab);
      activateTab(otherTab);
      otherTab.focus();
    });
  });

  const status = document.getElementById('auth-status');

  function showStatus(message, kind = 'info') {
    status.textContent = message;
    status.dataset.state = kind;
  }

  document.querySelectorAll('[data-password-toggle]').forEach((button) => {
    button.addEventListener('click', () => {
      const input = document.getElementById(button.dataset.passwordToggle);
      const showing = input.type === 'password';
      input.type = showing ? 'text' : 'password';
      button.textContent = showing ? 'Hide' : 'Show';
      button.setAttribute('aria-pressed', String(showing));
      button.setAttribute('aria-label', `${showing ? 'Hide' : 'Show'} password`);
    });
  });

  document.getElementById('signup-confirm-password').addEventListener('input', (event) => {
    event.currentTarget.setCustomValidity('');
  });

  document.querySelectorAll('.auth-panel').forEach((form) => {
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (!form.reportValidity()) {
        showStatus('Check the highlighted fields and try again.', 'error');
        return;
      }

      if (form.id === 'signup-panel') {
        const password = document.getElementById('signup-password');
        const confirmation = document.getElementById('signup-confirm-password');
        if (password.value !== confirmation.value) {
          confirmation.setCustomValidity('Passwords do not match.');
          confirmation.reportValidity();
          showStatus('Passwords do not match.', 'error');
          return;
        }
        showStatus('Account registration is unavailable because the Spring Boot and PostgreSQL backend is not present.', 'error');
        return;
      }

      showStatus('Sign in is unavailable because the Spring Boot and PostgreSQL backend is not present.', 'error');
    });
  });

  document.getElementById('forgot-password').addEventListener('click', (event) => {
    event.preventDefault();
    showStatus('Password recovery is unavailable until a backend recovery endpoint is configured.', 'error');
  });
})();
