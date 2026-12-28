# Tests use only made-up mail

Real mistakes are found in a review of the owner's own mail. But each one goes into the test questions only as a new version with made-up people and emails, never as the real text. The repo is public, and what was pushed once can't be taken back. Real mail also has other people in it, who never agreed to this.

## Considered options

- **Real mail with the names removed.** It is less work, but dates, amounts, and small details can still show who it is about, and one missed name stays public.
- **Real mail in a private place.** The tests would be closer to real use. But they couldn't run on GitHub, and the app promises to delete mail after 15 days.

## Consequences

- A made-up version has to fail in the same way as the real reply. If it doesn't, it isn't the same mistake.
- The review keeps its files outside the parts that go to GitHub and into the Docker image. The copy of an email is deleted once the made-up version is written.
- The review shows no mail of other users, because the privacy policy promises that nobody reads it.
