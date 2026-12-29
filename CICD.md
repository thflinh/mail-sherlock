# How a push gets to the site

[.github/workflows/ci.yml](.github/workflows/ci.yml) runs on every push. On `main` it also releases the new version.

```
Push
  ├── lint, tests, type check, page build, syntax check, search test
  │
  └── only on main, if they pass (all but the search test)
        ├── Build - Docker image       GitHub builds the app and stores it at ghcr.io/thflinh/mail-sherlock
        └── Deploy - AWS Lightsail     the server downloads and starts it
```

## What the deploy job does on the server

1. It downloads the new version. The site keeps running.
2. It stops the running version, but keeps it.
3. It starts the new version and opens `/health` for up to 3 minutes. That address only works if the app runs and reaches the database.
4. If it works, the old version is deleted. If not, the old version starts again, and the job fails, so GitHub emails you.

The site is away for about a minute in steps 2 and 3. Two versions never run at the same time, because both would check everyone's mail.

A version that didn't start stays on the server as `mail-sherlock-failed`, so you can read why:
```bash
docker logs mail-sherlock-failed
```
The job doesn't show these logs itself. Everyone can read the jobs of a public repo, and the logs can have text from real mail.

## Secrets

`EC2_HOST`, `EC2_USER`, and `EC2_SSH_KEY`, in the environment `ec2-production` ([DEPLOYMENT.md](DEPLOYMENT.md), Step 11). GitHub makes the key for downloading the image itself, for each run.

The app's own keys are only on the server, in `~/mail-sherlock/.env`. They are never in the image: GitHub doesn't have them, and [.dockerignore](.dockerignore) keeps them out when you build on your PC.

## Going back to an older version

Under **Actions**, open the run of the version you want, and run its **Deploy** job again. GitHub allows this for 30 days. The next push to `main` releases the newest code again, so also undo the change in the code.

## Watching a run

```bash
gh run watch --repo thflinh/mail-sherlock
```
