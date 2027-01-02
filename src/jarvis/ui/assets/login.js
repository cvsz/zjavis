(function () {
  const form = document.getElementById('loginForm');
  const errorEl = document.getElementById('error');
  const btn = document.getElementById('submitBtn');
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    errorEl.textContent = '';
    btn.disabled = true;
    btn.textContent = 'Signing in…';
    try {
      const res = await fetch('/api/v1/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          username: form.username.value,
          user_pwd: form.password.value,
        }),
      });
      if (!res.ok) {
        const text = await res.text();
        throw new Error(text || 'Login failed');
      }
      const data = await res.json();
      localStorage.setItem('jarvis_token', data.access_token);
      localStorage.setItem('jarvis_user', form.username.value);
      window.location.replace('/dashboard');
    } catch (err) {
      errorEl.textContent = err.message || 'Login failed. Try again.';
    } finally {
      btn.disabled = false;
      btn.textContent = 'Sign in';
    }
  });
})();
