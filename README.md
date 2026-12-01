# AI Job Agent — Genesis

A locally hosted job-search and application-preparation project running on Linux Mint.

## Current publishing status

This private GitHub repository is an initial version-control bootstrap. **The application source has not yet been published.** The working project remains on Genesis at `~/AI-Job-Agent`.

The project uses a Python virtual environment, a FastAPI dashboard, SQLite, scheduled jobs, and local application-preparation tooling.

## Privacy and deployment

Do not commit private resumes, contact records, applicant responses, local databases, email credentials, environment files, backups, generated reports, or browser runtime artifacts. Never assume GitHub privacy replaces a review of staged source files.

The repository is not a deployment system: the live Genesis service runs from the local working directory. No employer application is authorized merely by publishing this repository.

## Next step

Audit application source and tests, stage only approved files, and publish a separately reviewed source commit.

## Private report email configuration

Report destination addresses are stored **only on Genesis**, in the Git-ignored
`config/report_recipients.json` (owner-only permission `0600`). The expected
JSON keys are `daily` and `attorney`. A fresh checkout without this file has
**no configured recipients** and must not send either type of report.

SMTP credentials and the existing email-delivery enablement gate remain private.
The daily report destination and weekly attorney-report destination can differ;
the SMTP transport must use the address on the message being delivered.

Never commit the local recipient configuration, legal reports, credentials, or
application data. Synthetic browser tests may use reserved `example.invalid`
email addresses; these are not deliverable mailboxes.
