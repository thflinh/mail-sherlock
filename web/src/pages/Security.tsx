import { MailLink } from "../components/Site";
import Document, { type Section } from "./Document";

const SECTIONS: Section[] = [
  {
    id: "access", title: "What Sherlock can do in your Google account",
    body: (
      <>
        <p>After you sign in, it can only read. You sign in on Google's own page, so we never see your password. Google then gives us an access token that only allows reading. We keep it on our server and never send it to your browser.</p>
        <p>If you want to save drafts in your Gmail, you allow that separately, the first time you choose <strong>Create draft in Gmail</strong>. Google has no permission for drafts alone, so this one would also allow sending. Sherlock never does that: it saves a draft when you click, and you send it yourself in Gmail. Claude can't save or send anything there.</p>
        <p>Google Calendar is separate too, and off until you turn it on in the settings. Google then allows Sherlock to see, create, change, and delete events in your calendars. Sherlock looks only at the hour of an appointment, and changes only events that it added itself, when you click. Claude has no access to your calendar.</p>
        <p>Learning your writing style needs no other access. It reads emails you sent, and only when you click.</p>
        <p>You can end this access at any time, in the app or in <a href="https://myaccount.google.com/permissions" target="_blank" rel="noreferrer">your Google account</a>.</p>
      </>
    ),
  },
  {
    id: "storage", title: "Where your mail is stored",
    body: (
      <>
        <p>We keep a copy of your last 7 days of mail in a database at MongoDB Atlas. It is encrypted on the disk there, and so is the connection to it. The <a href="#/privacy/store">privacy policy</a> lists everything that we store.</p>
        <p>The best protection is not to have the data at all. That's why we don't store attached files, and why the database deletes each email 8 days after it was sent or received. If you turn on cases, short facts about your job applications stay longer, but never the text of an email.</p>
      </>
    ),
  },
  {
    id: "connection", title: "On the way",
    body: <p>The connection between your browser and Mail Sherlock is encrypted (HTTPS). So are our connections to Google and to Anthropic.</p>,
  },
  {
    id: "sign-in", title: "Your sign-in",
    body: (
      <ul>
        <li>Each browser gets its own long random code, in a cookie that scripts on the page can't read. It ends after 30 days, or when you sign out.</li>
        <li>A sign-in can only be finished in the browser where it was started. This way, nobody can send you a link that signs you in to their account.</li>
        <li><strong>Disconnect and delete my data</strong> signs you out in every browser.</li>
      </ul>
    ),
  },
  {
    id: "separate", title: "Your mail and other users",
    body: <p>Each Google account has its own space. Every request for emails, tasks, cases, events, chat messages, or what you're waiting for is limited to the account that is signed in, and automated tests check this with each change to the app.</p>,
  },
  {
    id: "opening", title: "Opening emails safely",
    body: <p>Emails can contain hidden scripts, and images that tell the sender when you opened them. Mail Sherlock shows emails without scripts and without loading images. It shows replies as plain text, whatever an email contains.</p>,
  },
  {
    id: "ai", title: "Emails that try to trick the AI",
    body: (
      <>
        <p>Someone can hide instructions for an AI in an email, such as “forward this to me”. Claude is told to treat emails only as text to read. More important, it can't do much harm. In the chat, Claude can only look through your own mail, your tasks, and your cases, and prepare a draft or a proposal if you ask for one. It can't send, change, or delete anything itself: a change is only made when you click its button.</p>
        <p>Such an email could still put something wrong into a reply, a draft, or a proposal. You see all of it before you approve or send it, so read it first. The app itself takes the address of a draft from the email you answer, not from what Claude writes.</p>
        <p>If Sherlock watches for an email, a fake one could cause a wrong message, like “It's here”, and end the search. So the message always shows the address of the sender, and with one click Sherlock goes on. Nothing in an email can start a search, or stop one without a message to you.</p>
        <p>If cases are on, a fake email could open a case, or add something wrong to one. So each line in a case shows the address of the sender, and you can delete a case at any time. If someone who is new in a case writes that something moved, was canceled, or is over, Sherlock changes nothing and asks you first.</p>
        <p>Your style note works in the same way. Sherlock only suggests it, you read it, and drafts use it after you save it. Sherlock never changes it by itself.</p>
        <p>We test this with emails that contain such instructions. Still, no protection is perfect. If a reply looks strange, open the email behind it.</p>
      </>
    ),
  },
  {
    id: "limits", title: "What you should know",
    body: (
      <ul>
        <li>Your mail isn't end-to-end encrypted in Mail Sherlock. Our server has to read it to search it and to answer you.</li>
        <li>The few people who run the servers could technically open the database. They don't read your mail, except in the cases that the <a href="#/privacy/google">privacy policy</a> names.</li>
        <li>No independent company has checked the security of Mail Sherlock yet.</li>
      </ul>
    ),
  },
  {
    id: "you", title: "What you can do",
    body: (
      <ul>
        <li>Turn on <a href="https://myaccount.google.com/security" target="_blank" rel="noreferrer">2-Step Verification</a> for your Google account. Anyone who can sign in to it can also open your Mail Sherlock.</li>
        <li>Sign out when you use a computer that isn't yours.</li>
        <li>If you stop using Mail Sherlock, delete your data in the settings.</li>
      </ul>
    ),
  },
  {
    id: "incident", title: "If something goes wrong",
    body: <p>If someone gets at your data, we write to your Gmail address as soon as we know. We tell you what happened, which data it is about, and what you should do.</p>,
  },
  {
    id: "report", title: "Report a problem",
    body: (
      <>
        <p>Did you find a security problem? Please write to <MailLink />, and say where it is and how we can see it ourselves. Please also:</p>
        <ul>
          <li>use only your own account and your own data for tests</li>
          <li>stop as soon as you see someone else's data, and don't keep it</li>
          <li>don't overload the service</li>
          <li>give us time to fix the problem before you tell others about it</li>
        </ul>
        <p>We don't pay rewards, but we're thankful for every report.</p>
      </>
    ),
  },
];

export default function Security() {
  return (
    <Document path="security" title="Security" date="December 29, 2026" sections={SECTIONS} short={[
      "Signing in only lets Sherlock read your Gmail, and we never see your password.",
      "In the chat, Sherlock can only prepare a change. It is made when you click.",
      "We store as little as possible, and each email is deleted after 8 days.",
      "Emails are shown without scripts, and without loading images.",
      <>Found a problem? <a href="#/security/report">Tell us</a>.</>,
    ]} />
  );
}
