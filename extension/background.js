// Opening the panel from the toolbar icon is what gives the helper access to that one tab.
chrome.action.onClicked.addListener(tab => { chrome.sidePanel.open({ tabId: tab.id }); });
