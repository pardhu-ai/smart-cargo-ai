(() => {
  const themeToggle = document.getElementById('theme-toggle');
  const themeKey = 'smartcargo-ai-theme';

  function setTheme(theme) {
    const selected = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.dataset.theme = selected;
    if (themeToggle) {
      themeToggle.setAttribute(
        'aria-label',
        `Switch to ${selected === 'light' ? 'dark' : 'light'} theme`,
      );
      themeToggle.setAttribute('aria-pressed', String(selected === 'dark'));
    }
    try {
      localStorage.setItem(themeKey, selected);
    } catch (_) {
      // Storage can be unavailable in private or restricted browsing contexts.
    }
  }

  let savedTheme = 'light';
  try {
    savedTheme = localStorage.getItem(themeKey) || 'light';
  } catch (_) {
    // Keep the default light theme when storage is unavailable.
  }
  setTheme(savedTheme);

  themeToggle?.addEventListener('click', () => {
    setTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light');
  });
})();
