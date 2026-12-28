# Cases keep facts longer than emails

The app deletes each email 15 days after it was sent, but a job application can run for months. So a case keeps short facts: the company, the role, the dates, and one line per event in Sherlock's own words, with a link to the email in Gmail. It never keeps the text of an email. A case is deleted 90 days after its last news, or whenever the user wants, and it exists only if the user turned cases on.

## Considered options

- **Keep the emails of a case longer.** The history would be complete, but the app would break its promise that all mail is gone after 15 days.
- **Read the emails from Gmail again each time.** Nothing would be stored, but each look at a case would cost a Claude call, and the history could change from one look to the next.

## Consequences

- A line can't be checked against the stored email after 15 days, only in Gmail. So the user can remove any line, and the stage follows from the lines that are left.
- A line stays when the user deletes its email in Gmail. It only loses its link.
- The privacy policy has to list cases with their own time limit.
