import "./Landing.css";
import iconUrl from "../assets/icon.png";

export default function Privacy() {
  return (
    <div className="ls-login-root">
      <div className="ls-orb ls-orb-1" />
      <div className="ls-orb ls-orb-2" />
      <div className="ls-orb ls-orb-3" />

      <section className="ls-left">
        <div className="ls-logo-row">
          <img src={iconUrl} alt="Mail Sherlock logo" className="ls-logo-icon-img" />
          <span className="ls-logo-text">Mail Sherlock</span>
        </div>
        <h1 className="ls-headline">
          Privacy
          <br />
          <em>Policy</em>
        </h1>
        <p className="ls-sub">
          This policy explains how Mail Sherlock Team uses and protects information when you connect your
          Google account to Mail Sherlock.
        </p>
      </section>

      <section className="ls-right">
        <div className="ls-card ls-doc-card">
          <p className="ls-card-eyebrow">Legal</p>
          <p className="ls-card-title">Privacy Policy</p>
          <p className="ls-card-sub">Effective date: December 26, 2026</p>

          <div className="ls-doc-content">
            <h3>1. Who we are</h3>
            <p>
              Mail Sherlock is operated by Mail Sherlock Team. If you have questions about this policy or
              want to request data deletion, contact us at <a href="mailto:ptlinhuni@gmail.com">ptlinhuni@gmail.com</a>.
            </p>

            <h3>2. Google data we access and store</h3>
            <p>
              Mail Sherlock requests Google scope <code>https://www.googleapis.com/auth/gmail.readonly</code>.
              This allows read-only access to your Gmail messages and metadata so the app can provide inbox
              search, summarization, and extraction features.
            </p>
            <p>
              While you are signed in, we check your Gmail every 10 minutes and store your emails from the last
              14 days in our database: sender, recipients, subject, date, text, read status, labels, and attachment names.
              We do not store the attachments themselves. We also store a search index built from that text,
              your Gmail address, and the access token Google gives us.
            </p>

            <h3>3. How data is used</h3>
            <p>
              We use Gmail-derived data only to provide user-requested product features and operate the
              service. Mail Sherlock does not send, delete, or modify your Gmail messages.
            </p>
            <p>
              Anthropic's Claude API processes some of this data for us. When you ask a question, we send it the
              question, up to 6 earlier messages from the same day, and the relevant parts of your emails. For some questions,
              like "What did I miss today?", it looks things up in several steps. One such question can send it parts
              of many of your stored emails, your name and Gmail address, and the tasks saved by task finding. When new
              mail arrives, we send it the sender, subject, and a short preview of some emails so it can label them.
              If you turn on task finding, which is off by default, we also send it the sender, recipients, subject,
              date, and text of your emails from the last 3 days and of new ones as they arrive, with earlier emails
              from the same conversations, except those Gmail marks as promotions or social. It finds what you have to do and who owes you a reply, and we store that
              with the sentence it comes from. You can turn it off again in the Today tab. We then stop sending your emails for this,
              and keep the tasks found so far until they are deleted as described below.
              Anthropic handles this data under
              its <a href="https://www.anthropic.com/legal/commercial-terms" target="_blank" rel="noreferrer">Commercial Terms</a>.
            </p>

            <h3>4. Sharing and advertising</h3>
            <p>
              We do not sell Google user data and we do not use Google user data for advertising. We only
              share data with service providers that help operate the app, including the Claude API, or when
              required by law. We use Google Analytics to count page visits. It does not receive your emails
              or questions.
            </p>

            <h3>5. Retention and deletion</h3>
            <p>
              We delete each email and its search index 15 days after it was sent or received, or at the next
              sync if you delete it in Gmail. A task found in an email is deleted a week after its deadline, or with
              the email if it has no deadline. If you delete the email in Gmail, its tasks are deleted at the next
              sync. We delete each chat message (which can quote your emails) 14 days after it was written, or right away
              if you clear the chat. We keep your Gmail address and your calendar events until you delete them.
            </p>
            <p>
              Signing out ends your session in that browser. Gmail stays connected, and we keep what is stored,
              but we stop checking for new mail once you are signed out everywhere. Sessions end after 30 days.
              To disconnect Gmail and delete everything we store about you right away, open the account menu in
              the app and choose <strong>Disconnect and delete my data</strong>. You can also revoke access in
              your Google account permissions, or ask us to delete your data by
              emailing <a href="mailto:ptlinhuni@gmail.com">ptlinhuni@gmail.com</a>.
            </p>

            <h3>6. Security</h3>
            <p>
              We apply reasonable safeguards including access controls, encrypted transport, and restricted
              internal access on a need-to-know basis.
            </p>
          </div>

          <div className="ls-doc-actions">
            <a href="#/" className="ls-doc-link">Back to Home</a>
            <a href="#/terms" className="ls-doc-link">View Terms</a>
          </div>
        </div>
      </section>
    </div>
  );
}
