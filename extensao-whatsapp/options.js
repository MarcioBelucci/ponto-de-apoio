const scriptId = 'render-outreach';
const form = document.querySelector('form');
const controls = document.querySelector('fieldset');
const address = document.querySelector('#render-url');
const remove = document.querySelector('#remove');
const status = document.querySelector('#status');
let savedPattern;

async function initialize() {
    const [script] = await chrome.scripting.getRegisteredContentScripts({ids: [scriptId]});
    savedPattern = script?.matches[0];
    address.value = savedPattern?.slice(0, -2) ?? '';
    remove.disabled = !savedPattern;
    controls.disabled = false;
}

form.addEventListener('submit', async event => {
    event.preventDefault();
    const url = URL.parse(address.value.trim());
    if (url?.protocol !== 'https:' || !url.hostname.endsWith('.onrender.com')
        || url.port || url.username || url.password) {
        status.textContent = 'Informe o endereço HTTPS do piloto no Render.';
        return;
    }

    const pattern = url.origin + '/*';
    const permissions = {origins: [pattern]};
    const previousPattern = savedPattern;
    controls.disabled = true;
    try {
        if (!await chrome.permissions.request(permissions)) {
            status.textContent = 'Permissão não concedida. O endereço anterior foi mantido.';
            return;
        }

        const script = {id: scriptId, js: ['outreach.js'], matches: [pattern], persistAcrossSessions: true};
        try {
            if (previousPattern) {
                await chrome.scripting.updateContentScripts([script]);
            } else {
                await chrome.scripting.registerContentScripts([script]);
            }
        } catch (error) {
            if (previousPattern !== pattern) {
                await chrome.permissions.remove(permissions);
            }
            throw error;
        }

        savedPattern = pattern;
        address.value = url.origin;
        if (previousPattern && previousPattern !== pattern) {
            await chrome.permissions.remove({origins: [previousPattern]});
        }
        status.textContent = 'Endereço salvo. Atualize a aba do piloto no Render antes de abrir um outreach.';
    } catch {
        status.textContent = 'O Chrome não concluiu a configuração. Reabra as opções e tente novamente.';
    } finally {
        remove.disabled = !savedPattern;
        controls.disabled = false;
    }
});

remove.addEventListener('click', async () => {
    controls.disabled = true;
    try {
        await chrome.permissions.remove({origins: [savedPattern]});
        await chrome.scripting.unregisterContentScripts({ids: [scriptId]});
        savedPattern = undefined;
        address.value = '';
        status.textContent = 'Endereço do Render removido. Atualize a aba do piloto para voltar a abrir os links normalmente.';
    } catch {
        status.textContent = 'O Chrome não concluiu a remoção. Reabra as opções e tente novamente.';
    } finally {
        remove.disabled = !savedPattern;
        controls.disabled = false;
    }
});

initialize().catch(() => {
    status.textContent = 'O Chrome não carregou as opções. Atualize esta página e tente novamente.';
});
