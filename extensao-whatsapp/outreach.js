if (location.origin === 'http://127.0.0.1:5000') {
    document.addEventListener('click', async event => {
        const link = event.target.closest('a[data-whatsapp-web]');
        if (!link || event.defaultPrevented || event.button !== 0
            || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
            return;
        }

        event.preventDefault();
        try {
            const response = await chrome.runtime.sendMessage({type: 'open-whatsapp', url: link.href});
            if (response?.ok) {
                return;
            }
        } catch {
            // Recarregar após atualizar a extensão restabelece a conexão.
        }
        alert('Não foi possível abrir o WhatsApp Web. Atualize o Ponto de Apoio e tente novamente.');
    });
}
