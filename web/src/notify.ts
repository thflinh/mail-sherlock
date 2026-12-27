// The browser's own notification when an email arrives that the user is waiting for. It needs an open tab.

const TOLD_KEY = "mailSherlockWatchTold"; // when the last news came that a tab of this browser has shown

/** The last messages about watches, from the server. No `text`: nothing in them is worth a notification. */
export type WatchNews = { id: string; at: string; text: string | null };

/** The browser asks only if the user hasn't answered yet, and only during a click. */
export function askToNotify() {
  if ("Notification" in window && Notification.permission === "default") Notification.requestPermission().catch(() => {});
}

/** Shows it only if the page is in the background, and in one tab. `text` has nothing from the email, because others can see the screen. */
export function notify(news: WatchNews, onClick: () => void) {
  const isTold = localStorage.getItem(TOLD_KEY) === news.at;
  localStorage.setItem(TOLD_KEY, news.at);
  if (isTold || !news.text || document.visibilityState === "visible" || !("Notification" in window) || Notification.permission !== "granted") return;
  try {
    const shown = new Notification(news.text, { tag: news.at });
    shown.onclick = () => {
      window.focus();
      onClick();
      shown.close();
    };
  } catch {
    // Android has no notifications without a service worker. The message is in the chat.
  }
}
