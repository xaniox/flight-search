const root = document.documentElement;
const themeSwitch = document.querySelector('.theme-switch');

function syncSwitch() {
  themeSwitch.setAttribute(
    'aria-checked',
    String(root.dataset.theme === 'light'),
  );
}

syncSwitch();
themeSwitch.addEventListener('click', () => {
  const theme = root.dataset.theme === 'light' ? 'dark' : 'light';
  root.dataset.theme = theme;
  syncSwitch();
  try {
    localStorage.setItem('flight-search:theme', theme);
  } catch {
    // The switch still works for this page when storage is unavailable.
  }
});
