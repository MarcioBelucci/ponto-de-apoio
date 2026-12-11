for (const form of document.querySelectorAll('[data-autosave]')) {
    const select = form.querySelector('select');
    const status = form.querySelector('[role="status"]');
    let savedValue = select.value;
    let saving = false;

    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (saving) {
            return;
        }

        const value = select.value;
        saving = true;
        select.setAttribute('aria-busy', 'true');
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
            } else {
                restoreValue(result.message);
            }
        } catch {
            restoreValue('Não foi possível confirmar o salvamento. Atualize a página ou tente novamente.');
        } finally {
            saving = false;
            select.removeAttribute('aria-busy');
            if (select.value !== savedValue) {
                form.requestSubmit();
            }
        }

        function restoreValue(message) {
            if (select.value === value) {
                select.value = savedValue;
            }
            status.textContent = message;
        }
    });

    select.addEventListener('change', () => form.requestSubmit());
    form.querySelector('button').remove();
}
