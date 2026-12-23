const recipients = document.querySelector('[data-campaign-recipients]');
const sentCount = document.querySelector('[data-campaign-sent]');
const resultCount = document.querySelector('[data-campaign-results]');
const progress = document.querySelector('[data-campaign-progress]');
const announcement = document.querySelector('[data-campaign-announcement]');
let pendingSends = Promise.resolve();

recipients.addEventListener('submit', event => {
    const form = event.target;
    if (!form.matches('[data-campaign-mark-sent]')) {
        return;
    }
    event.preventDefault();
    if (form.hasAttribute('aria-busy')) {
        return;
    }

    const button = form.querySelector('button');
    const feedback = form.querySelector('[role="status"]');
    const payload = new FormData(form);
    form.setAttribute('aria-busy', 'true');
    button.setAttribute('aria-disabled', 'true');
    feedback.removeAttribute('data-error');
    feedback.textContent = 'Salvando…';

    pendingSends = pendingSends.then(async () => {
        try {
            const response = await fetch(form.action, {
                method: 'POST',
                headers: {Accept: 'application/json'},
                body: payload,
            });
            const result = await response.json();
            if (!response.ok) {
                feedback.textContent = result.message;
                feedback.setAttribute('data-error', '');
                return;
            }
            updateRecipients(result, form);
        } catch {
            feedback.textContent = 'Não foi possível confirmar o envio. Confira a situação antes de tentar novamente.';
            feedback.setAttribute('data-error', '');
        } finally {
            form.removeAttribute('aria-busy');
            button.removeAttribute('aria-disabled');
        }
    });
});

function updateRecipients(result, form) {
    const viewport = {left: window.scrollX, top: window.scrollY};
    const currentBody = recipients.querySelector('[data-campaign-rows]');
    const existingRows = new Map(Array.from(currentBody.rows, row => [row.dataset.recipientId, row]));
    const changedRow = form.closest('[data-recipient-id]');
    const changedIndex = Array.from(currentBody.rows).indexOf(changedRow);
    const restoreFocus = changedRow?.contains(document.activeElement);
    const template = document.createElement('template');
    template.innerHTML = result.recipient_html;

    const freshBody = template.content.querySelector('[data-campaign-rows]');
    const updatedRows = Array.from(freshBody.rows, fresh => {
        const previous = existingRows.get(fresh.dataset.recipientId);
        existingRows.delete(fresh.dataset.recipientId);
        if (previous && previous.dataset.recipientStatus === fresh.dataset.recipientStatus
            && previous.dataset.recipientActive === fresh.dataset.recipientActive
            && previous.dataset.recipientEligible === fresh.dataset.recipientEligible) {
            const previousNotice = previous.querySelector('[data-other-outreaches]');
            const freshNotice = fresh.querySelector('[data-other-outreaches]');
            previousNotice.hidden = freshNotice.hidden;
            previousNotice.textContent = freshNotice.textContent;
            return previous;
        }
        if (previous?.querySelector('.message-preview')?.open) {
            fresh.querySelector('.message-preview').open = true;
        }
        previous?.remove();
        return fresh;
    });

    for (const outdated of existingRows.values()) {
        outdated.remove();
    }
    updatedRows.forEach((row, index) => {
        if (currentBody.rows[index] !== row) {
            currentBody.insertBefore(row, currentBody.rows[index] || null);
        }
    });

    currentBody.closest('table').hidden = updatedRows.length === 0;
    const empty = recipients.querySelector('.campaign-recipients-empty');
    empty.hidden = updatedRows.length > 0;
    recipients.querySelector('.campaign-recipient-pages').replaceWith(
        template.content.querySelector('.campaign-recipient-pages'),
    );

    sentCount.textContent = `${result.sent_total} de ${result.total} enviados`;
    resultCount.textContent = `${result.filtered_total} resultado(s)`;
    progress.max = result.total || 1;
    progress.value = result.sent_total;
    announcement.textContent = `Envio registrado. ${sentCount.textContent}.`;

    const submittedPage = Number(new URL(form.action).searchParams.get('page'));
    if (result.page !== submittedPage) {
        const currentUrl = new URL(window.location.href);
        currentUrl.searchParams.set('page', result.page);
        window.history.replaceState(window.history.state, '', currentUrl);
    }

    if (restoreFocus) {
        const updated = updatedRows.find(row => row.dataset.recipientId === changedRow.dataset.recipientId);
        const next = updatedRows[Math.min(changedIndex, updatedRows.length - 1)];
        const target = updated?.querySelector('[data-recipient-actions] summary')
            || next?.querySelector('[data-whatsapp-web], [data-campaign-mark-sent] select, [data-recipient-actions] summary')
            || empty;
        target.focus({preventScroll: true});
    }
    window.scrollTo(viewport);
}
