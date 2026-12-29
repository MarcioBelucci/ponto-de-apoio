let savingRecipient = false;

document.addEventListener('submit', async (event) => {
    const form = event.target;
    if (!form.matches('[data-pilot-recipient-form]') || !event.submitter) {
        return;
    }
    event.preventDefault();
    if (savingRecipient) {
        return;
    }
    const feedback = document.querySelector('#pilot-send-feedback');
    const data = new FormData(form, event.submitter);
    savingRecipient = true;
    event.submitter.disabled = true;
    try {
        const response = await fetch(form.action, { method: 'POST', body: data });
        const page = new DOMParser().parseFromString(await response.text(), 'text/html');
        const panel = page.querySelector('#pilot-recipient-panel');
        if (!response.ok || !panel) {
            throw new Error('Resposta inválida');
        }
        document.querySelector('#pilot-recipient-panel').replaceWith(panel);
        feedback.textContent = page.querySelector('.flash')?.textContent.trim() || 'Situação atualizada.';
    } catch {
        feedback.textContent = 'Não foi possível conferir a atualização. Atualize a página para revisar a situação.';
    } finally {
        event.submitter.disabled = false;
        savingRecipient = false;
    }
});
