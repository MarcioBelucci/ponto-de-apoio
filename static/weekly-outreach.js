for (const form of document.querySelectorAll('[data-autosave]')) {
    const control = form.querySelector('select, input[type="checkbox"]');
    const property = control.type === 'checkbox' ? 'checked' : 'value';
    const status = form.querySelector('[role="status"]');
    let savedValue = control[property];
    let saving = false;

    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (saving) {
            return;
        }

        const value = control[property];
        saving = true;
        control.setAttribute('aria-busy', 'true');
        status.textContent = 'Salvando…';

        try {
            const response = await fetch(form.action, {
                method: 'POST',
                headers: {Accept: 'application/json'},
                body: new FormData(form),
            });
            const result = await response.json();
            if (response.ok) {
                savedValue = value;
                status.textContent = result.message;
                form.dispatchEvent(new CustomEvent('ponto:autosave', {bubbles: true}));
            } else {
                restoreValue(result.message);
            }
        } catch {
            restoreValue('Não foi possível confirmar o salvamento. Atualize a página ou tente novamente.');
        } finally {
            saving = false;
            control.removeAttribute('aria-busy');
            if (control[property] !== savedValue) {
                form.requestSubmit();
            }
        }

        function restoreValue(message) {
            if (control[property] === value) {
                control[property] = savedValue;
            }
            status.textContent = message;
        }
    });

    control.addEventListener('change', () => form.requestSubmit());
    form.querySelector('button').remove();
}

const weeklyPageSize = document.querySelector('[data-weekly-page-size]');
if (weeklyPageSize) {
    weeklyPageSize.addEventListener('change', () => weeklyPageSize.form.requestSubmit());
}
