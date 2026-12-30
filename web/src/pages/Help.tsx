import { CalendarPicture, ReadingPicture, TasksPicture } from "../components/Pictures";
import { MailLink } from "../components/Site";
import Document, { Table, type Section } from "./Document";

const SECTIONS: Section[] = [
  {
    id: "start", title: "Getting started",
    body: (
      <>
        <p>Sign in with the Google account whose mail you want to ask about, and allow Mail Sherlock to read your Gmail. Your mail from the last 7 days then comes in, the newest first. That takes a few minutes, but the first emails are there within seconds, and you can ask your first question while the rest is still coming.</p>
        <p>The number below the question box shows how many emails are here.</p>
      </>
    ),
  },
  {
    id: "ask", title: "Asking questions",
    body: (
      <>
        <p>Write as you would to a person. The words don't have to be the same as in the email.</p>
        <Table head={["You want", "Ask for example"]} rows={[
          ["One fact", "When does my flight leave?"],
          ["A list", "Which emails haven't I read yet?"],
          ["An overview", "What did I miss yesterday?"],
          ["Your tasks", "What do I have to do this week?"],
          ["A number", "How many emails did I get from the library?"],
          ["To know if someone answered", "Has anyone replied about the refund?"],
          ["More about the last reply", "When is the second one due?"],
          ["To be told when an email comes", "Tell me when Dana writes"],
          ["Your job applications, if you turned on cases", "Where do my applications stand?"],
        ]} />
        <p>For a follow-up question, Sherlock remembers your last 3 questions of the day and their replies. For something from earlier, or from yesterday, name it again.</p>
        <p>You can ask up to 100 questions a day that take several look-ups, like overviews and lists. Drafts and proposals count too, and so do learning your writing style and asking Sherlock to watch for an email. Questions about a single email still work after that.</p>
      </>
    ),
  },
  {
    id: "check", title: "Checking an answer",
    body: (
      <>
        <p>AI can be wrong. Below an answer there is a button that opens the email it comes from. In a list, each entry has its own envelope button. If a reply says that it couldn't be linked to an email, be extra careful with it.</p>
        <p>On a computer, drag the left edge of an open email to make it wider. While an email is open, your questions are about that email. Close it with the × to ask about all of your mail again.</p>
        <ReadingPicture />
      </>
    ),
  },
  {
    id: "prepare", title: "Drafts and proposals",
    body: (
      <>
        <p>Sherlock can also prepare something for you. It shows you what it prepared, and you decide.</p>
        <Table head={["You want", "Write for example", "What you get"]} rows={[
          ["To answer an email", "Tell Dana that Thursday works", <>A draft, with the address it is for. Choose <strong>Create draft in Gmail</strong>. It then waits in the conversation, and you send it there.</>],
          ["Something in your calendar", "Add my flight to my calendar", <>A proposal with the day and time. Choose <strong>Add to calendar</strong>, or <strong>Change</strong> to correct it first.</>],
          ["To mark a task as done", "I paid the electric bill", <>A proposal with that task. Choose <strong>Mark as done</strong>. <strong>Undo</strong> brings it back.</>],
        ]} />
        <ul>
          <li>Sherlock never sends a draft. Only you can do that, in Gmail.</li>
          <li>Before your first draft in Gmail, Google asks if Mail Sherlock may manage drafts and send emails. Google has no permission for drafts alone. If you don't want that, click the copy icon at the top right of the draft, and paste the text into your reply in Gmail.</li>
          <li>For a proposal, it isn't enough to type “yes”. Only a click on its button changes something.</li>
          <li>Read a draft before you send it. Words in [brackets] are a gap that you have to fill in.</li>
          <li>To get a different draft, say what you want, like “make it shorter”. The new one comes below, and the old one stays.</li>
          <li>While an email is open, the <strong>Write a reply</strong> button asks for a draft for it. If Sherlock has to know something first, like whether you can come, it asks you.</li>
          <li>To mark something as done, task finding has to be on. Drafts and calendar events also work without it.</li>
        </ul>
      </>
    ),
  },
  {
    id: "style", title: "Drafts that sound like you",
    body: (
      <>
        <p>A style note says how you write. Once you have one, every new draft follows it. You find it in the settings, under <strong>Your writing style</strong>.</p>
        <ul>
          <li><strong>Learn from my sent emails</strong> reads emails you sent and suggests a note: how you start and sign, how long and how formal your emails are, and which words you like. The <a href="#/privacy/ai">privacy policy</a> says what is sent to Claude for this.</li>
          <li>Read the note, change what is wrong, and choose <strong>Save</strong>. Drafts don't use it before that.</li>
          <li>You can also write the note yourself. Then Sherlock doesn't read any older emails.</li>
          <li>What you ask for in the chat comes first, like “make it formal”. A draft also stays in the language of the email, and as formal as the conversation.</li>
          <li>Sherlock never changes the note by itself. You can learn it again at any time, and <strong>Delete note</strong> brings back drafts without it.</li>
        </ul>
      </>
    ),
  },
  {
    id: "watch", title: "Tell me when it arrives",
    body: (
      <>
        <p>Are you waiting for an email? Sherlock can look for it in your new mail and tell you when it comes.</p>
        <Table head={["You want", "Do this"]} rows={[
          ["To hear about an email that hasn't come yet", <>Ask for it, like “Has Amazon invited me to an interview?”. If there is nothing yet, choose <strong>Tell me when it arrives</strong> below the answer.</>],
          ["To ask for it directly", <>Write “Tell me when Dana writes”, and click the button.</>],
          ["To hear about every one", <>Write “Tell me every time my landlord writes”, and click the button.</>],
          ["To see what is running, or to stop it", <>Open <strong>Watching</strong> with the eye icon, or ask “What are you watching for?”. Each one has a button to stop it.</>],
        ]} />
        <p>When it comes, you get a message in the chat. It starts in one of three ways:</p>
        <ul>
          <li><strong>It's here:</strong> Sherlock is sure, and stops watching. If it's wrong, choose <strong>Not it, keep watching</strong>.</li>
          <li><strong>This could be it:</strong> Sherlock isn't sure, and goes on. If it's the right one, choose <strong>That's it, stop watching</strong>.</li>
          <li><strong>Not what you're waiting for, but about the same thing:</strong> for example a rejection. Sherlock goes on.</li>
        </ul>
        <p>Good to know:</p>
        <ul>
          <li>Under <strong>Watching</strong> you see for each one when it started, which emails Sherlock told you about, and when it last checked. What has ended stays there for 14 days.</li>
          <li>Sherlock only watches while you're signed in on some browser. The app can be closed. It checks for new mail about every 10 minutes.</li>
          <li>At your first click, your browser asks if it may show notifications. You get one if the email comes while Mail Sherlock is open in a tab in the background. With the app closed, the message waits in the chat.</li>
          <li>A notification shows only what you're waiting for, and nothing from the email.</li>
          <li>Sherlock looks for up to 10 emails at a time, each for 30 days. After that it tells you that it stopped, with a button to go on.</li>
          <li>AI can overlook an email or name a wrong one. Check who sent it before you act on it.</li>
        </ul>
      </>
    ),
  },
  {
    id: "today", title: "Today: your tasks",
    body: (
      <>
        <p>The Today view lists what you have to do, sorted by date. Open it with the checklist icon, and choose <strong>Turn on</strong> the first time. Sherlock then checks your mail from the last 3 days and each new email. The <a href="#/privacy/ai">privacy policy</a> says what is sent to Claude for this.</p>
        <TasksPicture rows={2} />
        <ul>
          <li><strong>On a computer:</strong> move the mouse over a task. A tickbox and a bin appear, to mark it as completed or to delete it.</li>
          <li><strong>On a phone:</strong> swipe a task to the right to complete it, or to the left to delete it.</li>
          <li>If a new email shows that a task is done or an appointment is canceled, Sherlock closes it for you. The email has to come from the same conversation, from the same company, or from you.</li>
          <li>If someone else writes that it's done, like a payment service, the task asks you: <strong>Is this done?</strong> Choose <strong>Yes</strong> or <strong>No</strong>. Anyone can send an email, so check who wrote it.</li>
          <li>Under <strong>Closed</strong> at the bottom you find what was completed in the last 7 days, by you or by Sherlock, and which email was the reason. Take the tick away to open a task again.</li>
          <li>If an email moves a task to another day, the task shows the new day. For 7 days you can unfold <strong>New date</strong> to see the old one, and choose <strong>Undo</strong> to bring it back.</li>
          <li><strong>Undo</strong> on a task that you just completed or deleted brings it back until you leave the Today view.</li>
          <li>Click a task to open its email.</li>
          <li>A reminder doesn't add a task again. But if someone else's email names another day, you see both, so check who sent it.</li>
          <li>Under <strong>Waiting for a reply</strong> you find people who haven't answered you for 3 days or more.</li>
        </ul>
        <p>Sherlock checks up to 100 conversations a day, the newest first. You can turn task finding off again in the settings.</p>
      </>
    ),
  },
  {
    id: "daily", title: "The daily message",
    body: (
      <>
        <p>When task finding is on, Sherlock writes first. The first time you open the chat on a new day, a short message says what is due today, what is overdue, and what is due in the next 3 days. If Sherlock closed or moved something since the last message, it says that too. It names up to 5 things and counts the rest. Below it are buttons that open the emails behind it.</p>
        <p>You get one message a day, the same on all your devices. If your mail is still being checked, it comes after that.</p>
        <p>Click <strong>Change</strong> under the message to turn it off, or to get it only from Monday to Friday. You can also do that in the settings.</p>
      </>
    ),
  },
  {
    id: "cases", title: "Cases: your job applications",
    body: (
      <>
        <p>Sherlock can follow your job applications over many emails. Turn on <strong>Cases</strong> in the settings. Sherlock then reads your mail from the last 7 days and each new email, and makes a case for each application. To see them, open <strong>Cases</strong> with the briefcase icon. The <a href="#/privacy/ai">privacy policy</a> says what is sent to Claude for this.</p>
        <p>A case is about one role at one company. It shows what comes next, what happened so far, and its stage:</p>
        <Table head={["Stage", "What it means"]} rows={[
          ["Applied", "You applied, or the company has your application."],
          ["Assessment", "You got an online test, a coding task, or a work sample to do."],
          ["Interview", "You're invited to an interview, or to a first call."],
          ["Offer", "The company offers you the job."],
          ["Closed", "It's over: rejected, withdrawn, accepted, no answer, or completed by you."],
        ]} />
        <p><strong>If Sherlock isn't sure,</strong> it saves nothing and asks you. A number at the briefcase icon shows that a question is waiting. The question goes away after 14 days, or when you choose one of these:</p>
        <ul>
          <li><strong>Yes</strong>, or the name of a case: the email belongs there.</li>
          <li><strong>New case</strong>: it's about another application of yours.</li>
          <li><strong>Not an application</strong>: Sherlock saves nothing, and leaves this conversation out from now on.</li>
        </ul>
        <p><strong>When you're done with an application,</strong> mark its case as completed. It moves to <strong>Closed</strong> at the bottom, and without the tick it's open again. You can also delete a case with its history. Your emails and tasks stay, and the same emails don't bring the case back.</p>
        <ul>
          <li><strong>On a computer:</strong> move the mouse over the case. A tickbox and a bin appear.</li>
          <li><strong>On a phone:</strong> swipe the case to the right to complete it, or to the left to delete it.</li>
        </ul>
        <p>Good to know:</p>
        <ul>
          <li>A case can start in the middle. If you applied more than 7 days before you turned cases on, the first line can be an interview.</li>
          <li>Anyone can write an email that looks like it comes from a company, and such an email can open a case. That's why each line shows the address of its sender. Check it before you answer or send documents.</li>
          <li>If someone new writes that an interview moved or that you were rejected, Sherlock asks you first.</li>
          <li>You get a message in the chat when an application reaches a new stage, or when a date changes.</li>
          <li>After 14 days without news, the case tells you. <strong>Write a friendly question</strong> then gets you a draft to the person who wrote last. After 60 days, Sherlock asks if you want to close the case.</li>
          <li>You can ask about your cases in the chat, like “When is my interview at Northlake?”. This also works when the emails are no longer here. To change a case, use the Cases view.</li>
          <li>Job ads don't open a case, and neither do recruiters who write first, until you answer them. If an application is missing, choose <strong>Add one</strong>.</li>
          <li>A case is deleted 90 days after its last news or its last date. If you turn cases off, the saved ones stay until then, and you see them again when you turn cases on.</li>
        </ul>
        <p>Sherlock reads up to 100 conversations a day for this, the newest first.</p>
      </>
    ),
  },
  {
    id: "calendar", title: "Calendar",
    body: (
      <>
        <p>The calendar icon opens a small calendar on top of the page. <strong>Add to calendar</strong> at a task or an appointment saves it there. <strong>Google Calendar</strong> opens Google's calendar with everything filled in, and you save it there yourself. You can also <a href="#/help/prepare">ask for an event in the chat</a>.</p>
        <CalendarPicture />
        <p>You can also connect Google Calendar in the settings. <strong>Add to calendar</strong> then adds the event to both calendars, and the link isn't needed anymore. Google first asks if Mail Sherlock may see, create, change, and delete events in your calendars.</p>
        <ul>
          <li>If something else is in your main Google calendar at the time of an appointment or a proposed event, Sherlock shows its name and time. An appointment counts as one hour. All-day events, events marked as free, and ones you declined don't count.</li>
          <li>If you move or delete an event here, its copy in Google follows. It doesn't work the other way: what you change in Google stays there.</li>
          <li>If an event is in your calendar and its task gets a new date, the button says <strong>Update the event</strong>. Nothing moves until you click it.</li>
          <li>If you turn Google Calendar off, the events stay there.</li>
        </ul>
        <p>Click a day to see only its events. Click an event that came from an email to open that email. You complete or delete an event the same way as <a href="#/help/today">a task</a>. A completed event stays in the calendar, crossed out. A deleted one can't be brought back.</p>
      </>
    ),
  },
  {
    id: "chat", title: "Your chat",
    body: <p>You have one chat, and it's the same on all your devices. A line shows where each day starts. Messages are deleted after 14 days. To delete all of them now, choose <strong>Clear chat</strong> in the settings.</p>,
  },
  {
    id: "new-mail", title: "New mail",
    body: <p>While you're signed in, Sherlock checks Gmail every 10 minutes. The postmark at the top shows when it last did. Click it to check right away. Emails that you delete in Gmail, or mark as spam, disappear here at the next check.</p>,
  },
  {
    id: "account", title: "Your account",
    body: (
      <>
        <p>Click your stamp in the top right corner to open the account menu:</p>
        <ul>
          <li><strong>Settings</strong> is where you change the daily message, turn off task finding, turn cases on or off, say how you write, clear the chat, and delete your data.</li>
          <li><strong>Sign out</strong> ends your session in this browser. Your data stays for the next time.</li>
        </ul>
        <p><strong>Disconnect and delete my data</strong> in the settings ends Sherlock's access to your Gmail and deletes everything we store about you. This can't be undone. Your emails in Gmail stay as they are.</p>
      </>
    ),
  },
  {
    id: "problems", title: "If something doesn't work",
    body: (
      <Table head={["What you see", "What to do"]} rows={[
        ["Google says “Access blocked”", <>Mail Sherlock is still being tested, and only invited accounts can sign in. Write to <MailLink /> if you want to try it.</>],
        ["“Reconnect” at the top", "Google has ended the access, for example because you changed your password. Click it and sign in again."],
        ["“Try again” at the top", "The last check for new mail failed. Click it. If it fails again, wait a few minutes."],
        ["Sherlock can't find an email", "Is it older than 7 days, or in spam or trash? Then Sherlock doesn't have it. If not, name the sender or the subject in your question."],
        ["An answer is wrong", "Open the email to check, and ask again with more details. If it stays wrong, please tell us."],
        ["You get no notification", "Mail Sherlock has to be open in a tab, and your browser has to allow notifications from it. You find that in the browser's settings for this website. The message is in the chat either way."],
        ["Task finding found nothing", "It only looks at your mail from the last 3 days and at new mail, and leaves out promotions and social mail."],
        ["An application is missing in Cases", "Sherlock adds it when an email of the last 7 days is about it. Promotions and social mail are left out. You can also add it yourself in the Cases view."],
      ]} />
    ),
  },
  {
    id: "contact", title: "Contact",
    body: <p>Write to <MailLink />. Please don't send us private emails or passwords. A description of the problem is enough.</p>,
  },
];

export default function Help() {
  return (
    <Document path="help" title="How to use Mail Sherlock" sections={SECTIONS} short={[
      "Ask about your mail in your own words.",
      "Open the email behind an answer to check it.",
      "Sherlock can prepare a reply or a calendar event. It never sends anything, and you decide with a click.",
      "Waiting for an email? Sherlock tells you when it arrives.",
      "Turn on Today to get a list of what you have to do.",
      "Turn on Cases to follow your job applications.",
      "Sherlock answers from your last 7 days of mail. Only your cases go back further.",
    ]} />
  );
}
