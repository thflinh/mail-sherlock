import Document, { Table, type Section } from "./Document";

const SECTIONS: Section[] = [
  {
    id: "needed", title: "What the app needs",
    body: (
      <>
        <p>A cookie is a small note that a website saves in your browser. “Local storage” is a similar place. Without the two cookies in this list, you can't sign in.</p>
        <Table head={["Name", "What it's for", "How long"]} rows={[
          [<code>ms_owner_session</code>, "Keeps you signed in. It holds only a random code.", "30 days, or until you sign out"],
          [<code>ms_login_state</code>, "Makes sure that a sign-in is finished in the browser where it was started.", "10 minutes"],
          [<code>mailSherlockSignedInAs</code>, "Your Gmail address, in local storage. When you sign out in one tab, the other tabs notice it here.", "Until you sign out"],
          [<code>mailSherlockHideOnboard</code>, "Remembers that you don't want to see the “Getting started” window again, in local storage.", "Until you clear your browser's data"],
          [<code>mailSherlockWatchTold</code>, "The time of the last news about an email you're waiting for, in local storage. It stops several tabs from showing the same notification.", "Until you clear your browser's data"],
        ]} />
      </>
    ),
  },
  {
    id: "statistics", title: "Counting page visits",
    body: (
      <>
        <p>We use Google Analytics to see how many people visit which page. It doesn't get your emails, your questions, or your Gmail address.</p>
        <Table head={["Name", "What it's for", "How long"]} rows={[
          [<code>_ga</code>, "Tells one visitor from another", "Up to 2 years"],
          [<code>_ga_997MB7GN9C</code>, "Knows which page visits belong together", "Up to 2 years"],
        ]} />
      </>
    ),
  },
  {
    id: "others", title: "Other companies",
    body: (
      <ul>
        <li>The fonts on this website come from Google. This saves no cookie, but Google sees your IP address when your browser loads them.</li>
        <li>Cloudflare protects the website from attacks. It may save a cookie to tell people from bots.</li>
      </ul>
    ),
  },
  {
    id: "control", title: "How to turn them off",
    body: (
      <ul>
        <li>In your browser's settings, you can delete cookies and local storage, or block them. If you block all of them, you can't sign in.</li>
        <li>Google offers an <a href="https://tools.google.com/dlpage/gaoptout" target="_blank" rel="noreferrer">add-on that turns off Google Analytics</a>. Blocking <code>_ga</code> cookies works too, and the app keeps working without them.</li>
      </ul>
    ),
  },
];

export default function Cookies() {
  return (
    <Document path="cookies" title="Cookies" date="December 26, 2026" sections={SECTIONS} short={[
      "Two cookies are for signing in.",
      "Two cookies are from Google Analytics, which counts page visits.",
      "We have no cookies for ads.",
    ]} />
  );
}
