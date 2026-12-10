const whatsappOrigin = 'https://web.whatsapp.com';
const appOrigin = 'http://127.0.0.1:5000';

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
    await chrome.windows.update(destination.windowId, {focused: true});
}

chrome.runtime.onMessage.addListener((message, sender, respond) => {
    if (sender.origin !== appOrigin || sender.frameId !== 0 || message?.type !== 'open-whatsapp') {
        return;
    }

    const url = URL.parse(message.url);
    if (url?.origin !== whatsappOrigin || url.pathname !== '/send'
        || url.username || url.password || !/^\d+$/.test(url.searchParams.get('phone') ?? '')) {
        respond({ok: false});
        return;
    }

    const navigation = pendingNavigation.then(() => openConversation(url.href));
    pendingNavigation = navigation.catch(() => {});
    navigation.then(() => respond({ok: true}), () => respond({ok: false}));
    return true;
});
