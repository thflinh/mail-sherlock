import { MailLink } from "../components/Site";
import Document, { Table, type Section } from "./Document";

const SECTIONS: Section[] = [
  {
    id: "who", title: "Who we are",
    body: <p>Mail Sherlock is run by the Mail Sherlock Team. In this policy, “we” means that team. If you have a question about your data, write to <MailLink />.</p>,
  },
  {
    id: "store", title: "What we store",
    body: (
      <>
        <p>When you connect your Gmail, Google asks if you allow Mail Sherlock to read it. The permission is called <code>https://www.googleapis.com/auth/gmail.readonly</code>. With it, we can read your emails, but we can't send, change, or delete them.</p>
        <p>Google asks for a second permission only if you want to save a draft in your Gmail. It is called <code>https://www.googleapis.com/auth/gmail.compose</code>, and it covers managing drafts and sending emails, because Google has none for drafts alone. We use it for one thing: saving a draft when you choose <strong>Create draft in Gmail</strong>. We never send an email with it.</p>
        <p>It asks for a third permission only if you turn on Google Calendar in the settings: <code>https://www.googleapis.com/auth/calendar.events.owned</code>. It covers seeing, creating, changing, and deleting events in the calendars you own. We use it for two things. When you open a page with an appointment, we look at what your main calendar has in that hour, and show you its name and time. We don't store that. And when you add an event in Mail Sherlock, or move or delete it, we do the same with its copy in your main calendar. We never change an event that Mail Sherlock didn't add.</p>
        <p>While you're signed in, we check your Gmail every 10 minutes. This is what we keep in our database:</p>
        <Table head={["What", "What is in it", "How long"]} rows={[
          ["Your emails", "The last 7 days: sender, recipients, subject, date, text, whether you have read them, labels, and the names of attached files. Also a search index made from the text. We don't store the attached files.", "Until 8 days after the email was sent or received. If you delete it in Gmail, until the next check."],
          ["Tasks", "Only if you turn on task finding: what you have to do, the day, the reason, and the sentence it comes from. Also who owes you a reply, and what changed: when a task was completed or got another day, the day it had before, and which email was the reason. If someone else writes that a task is done, also the sentence that says so.", "Until a week after the deadline, but at least 7 days after it was completed or you undid a new day. A task without a deadline is deleted 15 days after its email was sent or received. If you delete all emails of a task in Gmail, the task is deleted at the next check."],
          ["Your chat", "Your questions, the replies, which can quote your emails, the drafts and proposals below them, the daily messages, which name your tasks, and the messages about emails you were waiting for and about your job applications.", "Until 14 days after each message was written, or until you clear the chat."],
          ["Cases", "Only if you turn on cases: for each of your job applications the company, the role, and its history. For each event, the history has the day, one short sentence in Sherlock's words, a date if there is one, the address of the sender, and which email it comes from, but never the text of the email. Also what you add yourself, and the questions that Sherlock has for you about them.", "Until 90 days after the last news or the last date in the case, so longer than your emails. You can delete a case at any time. A question is deleted after 14 days at the latest. If you delete an email in Gmail, what the case says about it stays, without the link to it."],
          ["What you're waiting for", "Only if you ask Sherlock to tell you when an email arrives: a few words about that email, when it started and ends, when it was last checked, and which emails and conversations you were told about, with the day and how each email fits. Not what is in them.", "Until 14 days after it has ended. You can stop it at any time."],
          ["Your style note", "Only if you save one: a few lines about how you write, for example how you start and sign your emails.", "Until you delete it."],
          ["Calendar events", "The events you add in Mail Sherlock, also the ones from a proposal in the chat. For an event that is also in your Google Calendar, its ID there.", "Until you delete them."],
          ["Your account", "Your Gmail address, the access token that Google gives us, your settings, the day and time of your last daily message, how many questions you asked today, how many emails were compared with what you're waiting for, and the time and the title of the last message about that. For cases, how many conversations were read today, and which ones you said aren't about an application.", "Until you delete your data."],
          ["Sign-ins", "A random code for each browser you're signed in with.", "30 days, or until you sign out."],
          ["Technical logs", "Notes that our servers make to help us find problems, such as IP addresses, the pages requested, errors, and which Gmail address was checked.", "Only as long as we need them to find problems."],
        ]} />
        <p>We read older emails for only one thing: when you choose <strong>Learn from my sent emails</strong> in the settings. Each time you do, we look at up to 60 of the newest emails that you sent in the last 12 months. We don't store them for this. You get a suggestion for your style note, and we store the note only if you save it.</p>
        <p>If you have cases, we also ask Gmail once a day whether the older emails in them still exist. We keep nothing from those emails for this.</p>
      </>
    ),
  },
  {
    id: "use", title: "What we use it for",
    body: (
      <>
        <p>We use data from your Gmail only for what you see in the app: answering your questions, showing your emails, writing drafts for you, in your own style if you want that, saving them in your Gmail when you click, finding your tasks, following your job applications, telling you once a day what is due, telling you when an email arrives that you're waiting for, and filling your calendar. We use your Google Calendar only to show you what else is at the time of an appointment, and to keep the copies of your events there. We also use technical logs to keep the service running and safe.</p>
        <p>We don't use your data for ads, and we don't sell it.</p>
      </>
    ),
  },
  {
    id: "ai", title: "What we send to Claude",
    body: (
      <>
        <p>Claude is an AI made by the company Anthropic. It writes the replies, and for that it has to see some of your data:</p>
        <Table head={["When", "What Claude gets"]} rows={[
          ["You ask a question", "The question, up to 6 earlier messages from the same day with their drafts and proposals, and the parts of your emails that matter for it. If cases are on, also the names of the companies where you applied. Some questions, like “What did I miss today?”, take several look-ups. One of those can send parts of many of your stored emails, your name and Gmail address, your tasks, and, if cases are on, your cases."],
          ["You ask for a draft or a proposal", "The same as for a question with several look-ups. For a draft, that includes the conversation it answers. If you have a style note, Claude gets that too."],
          ["You choose “Learn from my sent emails”", "The text of up to 30 emails that you sent in the last 12 months, and who got them. The subject, the date, and the text you quoted are left out."],
          ["New mail arrives", "The sender, the subject, and a short preview of some emails, so that it can label them, for example as “work”."],
          ["You're waiting for an email", "What you're waiting for, and the sender, the subject, the day, and the start of the text of each new email, also of promotions. This happens only while Sherlock is watching for something. It also gets what you're waiting for with each question you ask, so that it doesn't offer the same thing twice."],
          ["Task finding is on", "The sender, recipients, subject, date, and text of your emails from the last 3 days and of new ones as they arrive, with earlier emails from the same conversations. Also the tasks and appointments that were already found, with the sender's address, so that a reminder isn't listed twice and a task is closed when another email shows that it's done. Emails that Gmail marks as promotions or social are left out."],
          ["Cases are on", "Your name, and the sender, recipients, subject, date, and text of your emails from the last 7 days and of new ones as they arrive, with earlier emails from the same conversations. If the sender wrote to you about an application before, also which one it was. If an email has news about an application, also what is in your saved cases, so that the news gets into the right one. Emails that Gmail marks as promotions or social are left out."],
          ["You choose “Write a friendly question” in a case", "What is in that case, your name, and your style note, if you have one."],
        ]} />
        <p>Claude gets nothing from your Google Calendar.</p>
        <p>Task finding is off until you turn it on in the Today view. When you turn it off again in the settings, we stop sending your emails for it. The tasks that were already found stay until they are deleted as described above.</p>
        <p>While task finding is on, the chat starts each day with a daily message that says what is due. Our server writes it from the tasks that were already found, without Claude. If you ask something later that day, Claude can get it as one of the earlier messages. You can turn it off in the settings.</p>
        <p>Cases are off until you turn them on in the settings. When you turn them off again, we stop sending your emails for them. The saved cases stay until they are deleted as described above.</p>
        <p>The messages that an email has arrived, or that there is news about an application, are written by our server, with one sentence about each email from Claude. The notification in your browser, for an email you're waiting for, comes from the page itself, without another company, and has nothing from the email in it.</p>
        <p>Learning your writing style doesn't train an AI. Claude reads the emails once and writes the note.</p>
        <p>Anthropic handles this data under its <a href="https://www.anthropic.com/legal/commercial-terms" target="_blank" rel="noreferrer">Commercial Terms</a>. They don't allow Anthropic to train its models on it. Anthropic normally deletes it <a href="https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data" target="_blank" rel="noreferrer">within 30 days</a>, but can keep it longer if the law or its rules against misuse require that.</p>
      </>
    ),
  },
  {
    id: "google", title: "Google's rules for your data",
    body: (
      <>
        <p>Mail Sherlock's use and transfer of information received from Google APIs will adhere to the <a href="https://developers.google.com/terms/api-services-user-data-policy" target="_blank" rel="noreferrer">Google API Services User Data Policy</a>, including the Limited Use requirements. In practice, this means:</p>
        <ul>
          <li>We use the data from your Gmail and your Google Calendar only for features that you can see in the app.</li>
          <li>We never sell it, and never use it for ads or to decide about loans.</li>
          <li>We don't train AI models on it.</li>
          <li>Nobody on our team reads your emails or your calendar, unless you allow it for a specific problem, it's needed for security, or the law requires it.</li>
          <li>If we ever want to use it in a new way, we ask you first.</li>
        </ul>
      </>
    ),
  },
  {
    id: "companies", title: "Companies that help us run it",
    body: (
      <>
        <p>We share data only with the companies that we need to run Mail Sherlock, or when the law requires it.</p>
        <Table head={["Company", "What it does for us", "What it gets"]} rows={[
          ["Google", "Sign-in, Gmail, and Google Calendar, page statistics, and the fonts on this website", "Your sign-in, which pages you visit, and what you save in your Gmail or your Google Calendar"],
          ["Anthropic", "Its AI Claude writes the replies, finds tasks, follows job applications, looks for the emails you're waiting for, and labels emails", "What is listed under “What we send to Claude”"],
          ["MongoDB", "Runs our database", "Everything listed under “What we store”, except the logs"],
          ["Amazon Web Services", "Runs our server", "Everything the app works with"],
          ["Cloudflare", "Delivers the website and protects it from attacks", "The traffic between your browser and our server"],
        ]} />
        <p>These companies can process data in other countries than yours, for example in the United States.</p>
        <p>We count page visits with Google Analytics. It doesn't get your emails, your questions, or your Gmail address. The <a href="#/cookies">cookies page</a> says what it saves in your browser.</p>
      </>
    ),
  },
  {
    id: "deleting", title: "Deleting your data",
    body: (
      <>
        <p>Most of it is deleted automatically, as shown under <a href="#/privacy/store">What we store</a>. You can also do it yourself, in the settings of the app:</p>
        <ul>
          <li><strong>Disconnect and delete my data</strong> deletes everything we store about you right away, ends our access to your Gmail and your Google Calendar, and signs you out everywhere. Your emails and drafts in Gmail, and your events in Google Calendar, stay as they are. Technical logs, and what Anthropic already got, are deleted later, as described above.</li>
          <li><strong>Delete note</strong> deletes your style note. New drafts are then written without it.</li>
          <li><strong>The bin on a case</strong>, or a swipe to the left on a phone, deletes the case with its history.</li>
          <li><strong>Clear chat</strong> deletes all messages of your chat, with their drafts and proposals, on all your devices. Events that you added to your calendar, tasks that you marked as done, your cases, and drafts that you saved in Gmail stay. Sherlock also goes on watching for the emails you're waiting for. To end that, stop each one under “Watching”.</li>
        </ul>
        <p>The settings are in the account menu, behind your stamp in the top right corner. <strong>Sign out</strong>, in the same menu, only ends your session in that browser. Your Gmail stays connected, and we keep what is stored. When you're signed out everywhere, we stop checking for new mail, also for the emails you're waiting for.</p>
        <p>You can also remove Mail Sherlock in <a href="https://myaccount.google.com/permissions" target="_blank" rel="noreferrer">your Google account</a>. We then can't open your Gmail or your Google Calendar anymore, but this doesn't delete what is already stored. If you can't sign in, write to <MailLink />, and we delete it for you.</p>
      </>
    ),
  },
  {
    id: "rights", title: "Your rights",
    body: (
      <>
        <p>You can ask us for a copy of your data, and you can ask us to correct or delete it. Depending on where you live, you may have more rights, for example to object to how we use it. Write to <MailLink />.</p>
        <p>If you're not happy with our answer, you can complain to the data protection authority where you live.</p>
      </>
    ),
  },
  {
    id: "others", title: "Other people and children",
    body: (
      <>
        <p>Your mailbox also contains data about the people who write to you. We protect it in the same way and use it only for what you see in the app. If cases are on, the addresses of people who wrote to you about a job application stay in your case, for as long as it exists.</p>
        <p>Mail Sherlock isn't made for children under 13. If you know that a child uses it, please tell us, and we delete the data.</p>
      </>
    ),
  },
  {
    id: "security", title: "Security",
    body: <p>The <a href="#/security">security page</a> explains how we protect your data and how you can report a problem.</p>,
  },
  {
    id: "changes", title: "Changes to this policy",
    body: <p>When we change this policy, we also change the date at the top. This page always shows the version that applies.</p>,
  },
];

export default function Privacy() {
  return (
    <Document path="privacy" title="Privacy policy" date="December 29, 2026" sections={SECTIONS} short={[
      "Mail Sherlock reads your Gmail. It never sends, changes, or deletes your mail, and it saves a draft there only when you click.",
      "We store your last 7 days of mail so that you can search it. Older mail is deleted automatically.",
      "If you turn on cases, short facts about your job applications stay longer, but never the text of an email.",
      "Claude, an AI by Anthropic, gets the parts of your mail that it needs to answer you.",
      "We don't sell your data, and we don't use it for ads.",
      "You can delete everything in the app at any time.",
    ]} />
  );
}
