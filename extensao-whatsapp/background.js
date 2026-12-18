const whatsappOrigin = 'https://web.whatsapp.com';
const localOrigins = new Set([
    'http://127.0.0.1:5000',
    'http://127.0.0.1:5001',
    'http://localhost:5000',
    'http://localhost:5001',
]);

let lastTabId;
let pendingNavigation = Promise.resolve();

async function openConversation(url) {
    const tabs = await chrome.tabs.query({});
    const whatsappTabs = tabs.filter(tab => (tab.pendingUrl || tab.url)?.startsWith(whatsappOrigin + '/'));
    const tab = whatsappTabs.find(tab => tab.id === lastTabId)
        ?? whatsappTabs.find(tab => tab.active)
        ?? whatsappTabs[0];
    const destination = tab
        ? await chrome.tabs.update(tab.id, {url, active: true})
        : await chrome.tabs.create({url});
    lastTabId = destination.id;
    await chrome.windows.update(destination.windowId, {focused: true}).catch(() => {});
}

async function canOpenFrom(origin) {
    if (localOrigins.has(origin)) {
        return true;
    }
    if (!origin?.startsWith('https://')) {
        return false;
    }
    const [script] = await chrome.scripting.getRegisteredContentScripts({ids: ['render-outreach']});
    const pattern = origin + '/*';
    return script?.matches.includes(pattern) && await chrome.permissions.contains({origins: [pattern]});
}

chrome.runtime.onMessage.addListener((message, sender, respond) => {
    if (sender.frameId !== 0 || message?.type !== 'open-whatsapp') {
        return;
    }

    const url = URL.parse(message.url);
    if (url?.origin !== whatsappOrigin || url.pathname !== '/send'
        || url.username || url.password || !/^\d+$/.test(url.searchParams.get('phone') ?? '')) {
        respond({ok: false});
        return;
    }

    const navigation = pendingNavigation.then(async () => {
        if (!await canOpenFrom(sender.origin)) {
            return {ok: false};
        }
        await openConversation(url.href);
        return {ok: true};
    });
    pendingNavigation = navigation.catch(() => {});
    navigation.then(respond, () => respond({ok: false}));
    return true;
});
