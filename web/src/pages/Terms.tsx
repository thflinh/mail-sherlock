import { MailLink } from "../components/Site";
import Document, { type Section } from "./Document";

const SECTIONS: Section[] = [
  {
    id: "agreement", title: "These terms",
    body: (
      <>
        <p>These terms are an agreement between you and the Mail Sherlock Team (“we”). By using Mail Sherlock, you accept them. If you don't agree, please don't use it.</p>
        <p>The <a href="#/privacy">privacy policy</a> explains what happens to your data.</p>
      </>
    ),
  },
  {
    id: "service", title: "What Mail Sherlock does",
    body: (
      <>
        <p>Mail Sherlock answers questions about the last 7 days of your Gmail. If you want, it also finds tasks in your mail, follows your job applications, keeps a calendar, and writes drafts of your replies.</p>
        <p>For this, you connect a Google account and allow read-only access (<code>https://www.googleapis.com/auth/gmail.readonly</code>). If you want to save drafts in your Gmail, you also allow that (<code>https://www.googleapis.com/auth/gmail.compose</code>). The same goes for your Google Calendar (<code>https://www.googleapis.com/auth/calendar.events.owned</code>). Mail Sherlock never sends, changes, or deletes emails in Gmail.</p>
        <p>Using it is free at the moment. If that changes, we tell you before you have to pay anything.</p>
      </>
    ),
  },
  {
    id: "who", title: "Who can use it",
    body: (
      <ul>
        <li>You have to be at least 13, and old enough to have your own Google account where you live.</li>
        <li>Only connect a mailbox that is yours, or that you are allowed to use this way. For an account from work or school, check its rules first.</li>
        <li>Keep your Google account safe. Anyone who can sign in to it can also open your Mail Sherlock.</li>
      </ul>
    ),
  },
  {
    id: "answers", title: "Answers can be wrong",
    body: (
      <>
        <p>The replies, drafts, proposals, tasks, cases, and dates come from an AI. They can be wrong, incomplete, or out of date, and Mail Sherlock can miss an email or a deadline. Open the email and check it before you act on an answer, above all if it's about money, a contract, your health, or a deadline.</p>
        <p>Mail Sherlock never sends a draft. If you send one, it is your own message, so read it first.</p>
        <p>A reply isn't legal, medical, or financial advice.</p>
      </>
    ),
  },
  {
    id: "mail", title: "Your mail stays yours",
    body: <p>Your emails and what you write in the chat belong to you. You only allow us to store and process them so that Mail Sherlock works for you, in the way the <a href="#/privacy">privacy policy</a> describes.</p>,
  },
  {
    id: "rules", title: "What isn't allowed",
    body: (
      <>
        <p>Please don't use Mail Sherlock to:</p>
        <ul>
          <li>read someone else's mail without their permission</li>
          <li>break the law or harm other people</li>
          <li>get at the data of other users, or get around limits and protections</li>
          <li>overload the service, or use it with automated programs</li>
          <li>sell it or offer it as your own service</li>
        </ul>
        <p>If you want to look for security problems, follow the rules on the <a href="#/security/report">security page</a>.</p>
      </>
    ),
  },
  {
    id: "others", title: "Other companies",
    body: <p>Mail Sherlock needs services from other companies, such as Google and Anthropic. If one of them doesn't work, changes, or ends, parts of Mail Sherlock may stop working. Your Google account is subject to Google's own terms.</p>,
  },
  {
    id: "changes-service", title: "Changes and interruptions",
    body: <p>We may change Mail Sherlock, limit how much you can use it, or stop it for a while or for good. If we shut it down for good, we delete the data that we store about you.</p>,
  },
  {
    id: "ending", title: "Ending the agreement",
    body: (
      <>
        <p>You can stop at any time: choose <strong>Disconnect and delete my data</strong> in the settings.</p>
        <p>We may block an account that breaks these terms, puts the service or other users at risk, or has to be blocked by law.</p>
      </>
    ),
  },
  {
    id: "warranty", title: "No guarantee",
    body: <p>Mail Sherlock is provided “as is” and “as available”. As far as the law allows, we give no guarantee that it always works, that it has no errors, that it finds everything, or that it fits a certain purpose.</p>,
  },
  {
    id: "liability", title: "Liability",
    body: (
      <>
        <p>As far as the law allows, we aren't liable for indirect damage, or for damage caused by a wrong or missing answer, a missed deadline, lost data, or an interruption of the service.</p>
        <p>Some rights can't be limited by law. These terms don't change them.</p>
      </>
    ),
  },
  {
    id: "changes", title: "Changes to these terms",
    body: <p>When we change these terms, we also change the date at the top. If you keep using Mail Sherlock after that, the new version applies to you.</p>,
  },
  {
    id: "contact", title: "Contact",
    body: <p>Questions about these terms? Write to <MailLink />.</p>,
  },
];

export default function Terms() {
  return (
    <Document path="terms" title="Terms of service" date="December 29, 2026" sections={SECTIONS} short={[
      "Connect only a mailbox that you are allowed to use.",
      "AI can be wrong. Check the email before you rely on an answer.",
      "Your mail stays yours.",
      "Mail Sherlock is free at the moment and comes without a guarantee.",
      "You can stop and delete your data at any time.",
    ]} />
  );
}
