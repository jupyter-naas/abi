const toolbar = window.browserToolbar;
const instance = document.querySelector('#instance');
const error = document.querySelector('#error');

document.querySelector('#connection').onsubmit = async (event) => {
  event.preventDefault();
  error.textContent = '';
  try {
    await toolbar.connect(instance.value);
  } catch {
    error.textContent = 'Vérifie l’adresse de Nexus. Les instances distantes doivent utiliser HTTPS.';
  }
};

toolbar.onState((state) => {
  if (document.activeElement !== instance) instance.value = state.nexusUrl || '';
  error.textContent = state.connectionError || '';
});
