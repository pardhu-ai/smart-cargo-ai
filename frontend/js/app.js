(() => {
  const intro = document.getElementById('intro');
  const tagline = document.getElementById('intro-tagline');
  const firstLine = document.getElementById('intro-line-one');
  const secondLine = document.getElementById('intro-line-two');
  const site = document.getElementById('site');
  const themeToggle = document.getElementById('theme-toggle');
  const themeKey = 'smartcargo-ai-theme';
  const introKey = 'smartcargo-ai-intro-seen';
  const lineOne = 'Optimizing Every Inch.';
  const lineTwo = 'Simplifying Every Move.';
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

  let hasSeenIntro = false;
  try { hasSeenIntro = sessionStorage.getItem(introKey) === '1'; } catch (_) { /* Show the intro when session storage is unavailable. */ }

  if (hasSeenIntro) {
    intro.hidden = true;
    site.hidden = false;
  } else {
    try { sessionStorage.setItem(introKey, '1'); } catch (_) { /* The intro still runs without session storage. */ }

    const typingText = `${lineOne}${lineTwo}`;
    const typingInterval = 42;
    const pauseAfterTyping = 700;
    const fadeDuration = 600;
    let characterIndex = 0;

    function typeNextCharacter() {
      const typedText = typingText.slice(0, characterIndex + 1);
      firstLine.textContent = typedText.slice(0, lineOne.length);
      secondLine.textContent = typedText.slice(lineOne.length);
      characterIndex += 1;

      if (characterIndex < typingText.length) {
        window.setTimeout(typeNextCharacter, typingInterval);
        return;
      }

      window.setTimeout(() => {
        intro.classList.add('is-leaving');
        window.setTimeout(() => {
          intro.hidden = true;
          site.hidden = false;
        }, fadeDuration);
      }, pauseAfterTyping);
    }

    tagline.setAttribute('aria-label', `${lineOne} ${lineTwo}`);
    typeNextCharacter();
  }

})();
