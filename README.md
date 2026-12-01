# AI Job Agent — Genesis

A locally hosted job-search and application-preparation project running on Linux Mint.

## Current publishing status

The private GitHub repository now includes all currently active Python application modules. **This is not yet a verified standalone installation.** The live project remains on Genesis at `~/AI-Job-Agent`.

The project uses a Python virtual environment, a FastAPI dashboard, SQLite, scheduled jobs, and local application-preparation tooling.

## Privacy and deployment

Do not commit private resumes, contact records, applicant responses, local databases, email credentials, environment files, backups, generated reports, or browser runtime artifacts. Never assume GitHub privacy replaces a review of staged source files.

The repository is not a deployment system: the live Genesis service runs from the local working directory. No employer application is authorized merely by publishing this repository.

## Next step

Use `python3 -m tools.repository_readiness --json` on Genesis to inventory remaining packaging gaps. Review missing active templates and installation/service files individually before publication. Do not upload personalized branding, local systemd paths, or user data without review.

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

## Live application release status

The latest release preflight on Genesis remains `safe_testing_candidate`.
Unattended employer submissions are **not** enabled. The observed blockers are:

- No individually attested job reviews for the current pilot candidates.
- The guarded JavaScript submission adapter has no verified real-employer receipts.
- No current high-scoring Greenhouse candidate cleared read-only live-form compatibility.

The correct next pilot is a **single user-reviewed compatible posting**, with
explicit per-posting authorization and a verified employer confirmation.
Do not infer submission from a locally prepared resume, a simulated POST,
or a dashboard status alone.

## Dependency snapshot

`requirements.txt` lists direct dependencies installed in the working Genesis
virtual environment. `requirements-browser.txt` separately pins Playwright.
This is a **reference snapshot**, not a complete, independently verified lockfile.
Fresh-machine installation, browser setup, systemd paths, and local data bootstrap
must be validated before describing this repository as deployable.

## Controlled pilot triage (read-only)

Run `python3 -m app.pilot_triage` on Genesis to see a minimal redacted list of
posting IDs, preliminary scores, observed form issues, and required reviews.
This command neither contacts employers nor changes application status. It is
not a release authorization. A job with a high score still needs verified
qualifications, salary review where required, form compatibility, and explicit
individual pilot authorization before any live attempt.

### Compatibility evidence expiration

The read-only pilot triage now treats an employer-form inspection as fresh only
when its generated timestamp is timezone-aware and within the past 24 hours
(with a five-minute clock-skew tolerance). Missing or outdated evidence adds a
required fresh inspection; it never grants authorization or bypasses employer
authentication, consent, or required questions.

### Bind pilot evidence to the current posting

The read-only triage compares the SHA-256 of each inspected posting URL against
the active saved job URL. If the job is dismissed, inactive, missing or changed,
triage requires revalidation. It never emits the raw URLs, personal information,
or an authorization. Existing approval and real-submission locks remain separate.

### Offline pilot candidate supply inventory

Use `python3 -m app.pilot_candidate_inventory` on Genesis to check how many
active saved jobs meet the score floor, the conservative qualification screen,
and supported Greenhouse host requirements. It makes **no HTTP requests**, sends
no employer applications, and outputs only counts and saved job IDs (no URLs,
names, or applicant information). These counts help distinguish a discovery
problem from a form automation problem. Preliminary eligibility is never a
verified match or a submission authorization.

### Distinguish unscored jobs from poor-fit jobs

The offline candidate inventory now separates valid below-threshold scores from
unscored jobs awaiting an existing model-evidence review and from newly
assessable unscored jobs. It **does not** automatically retry previous model
assessment failures, change stored scores, or convert preliminary matches into
verified qualifications. Address the evidence review queue rather than treating
missing scores as evidence of poor fit.

### Evidence review backlog (read-only)

Run `python3 -m app.match_failure_triage` to distinguish preliminary AI
assessments awaiting verification from failed evidence audits, incomplete
verification and contradictory evidence. The command highlights active
preliminary scores of 75+ only as **manual review leads**, never verified
matches. It never writes scores, replays model calls, authorizes applications,
or contacts employers. An independently checked qualification decision remains
necessary even when the listed salary minimum is above the configured floor.

### Provisional lead review before an attended application

Run `python3 -m app.pilot_lead_review` to see a redacted, read-only checklist
for active provisional 75%+ AI matches. The report distinguishes supported
Greenhouse hosts from external manual application sites, highlights listed
salary minimums, and flags role-title and education/credential review needs.
A count of zero extracted requirements **does not** mean none are required:
read the current full posting. No score, approval, employer contact, or
submission status is modified by this command.

### Disney provisional lead #398 — official source check (2026-12-01)

The saved official Disney English URL for the **Production Systems Engineer**
role returned 404 in a public source check. The same requisition's localized
Disney careers page remained accessible at
`https://emplois.disneycareers.com/emploi/los-angeles/production-systems-engineer/391/103169129888`
(Job ID **10154340**, posted November 11, 2026). A **different** Disney posting,
*Production Systems Engineer - Field Services* (Job ID **10154324**), appears
at `https://www.disneycareers.com/en/job/los-angeles/production-systems-engineer-field-services/391/103260481248`.
These IDs must not be treated as interchangeable, and this check does not
establish employer-side application availability or approve job #398.

The public Disney posting for #398 lists a degree **and/or equivalent work
experience**, infrastructure and endpoint support, production/broadcast
workflows and nonstandard scheduling. `app.pilot_lead_review` now surfaces
those as manual-review questions without claiming verified eligibility.
No saved application destination, job URL, score or status was changed.

### Private source-exact resume evidence brief

`python3 -m app.pilot_evidence_brief --job-id 398` creates a **local-only,
owner-readable** JSON review under
`data/application_readiness/private_evidence_briefs/`. It pairs literal
posting work-area keywords with exact profile evidence spans, identifies
unmatched topics and preserves a conservative checklist. This is **not** a
new resume, an attestation that mandatory experience is met, or authority to
apply. The generated brief can contain private profile excerpts; never
commit, publish or email it without explicit review and authorization.

### Disney resume draft — local/private review only

Run `python3 -m app.disney_resume_draft` to generate a source-anchored,
two-page PDF draft plus a private JSON with exact profile-fact IDs and a
**separate** qualification-gap checklist for Disney job #398. No model-written
qualification, degree or certification is added; career facts are extracted
from the existing master career profile. Confirm contact information and
resume wording before using the PDF. Both draft files remain local under
`data/application_readiness/private_resume_drafts/` with owner-only file
permissions, ignored by Git. Do not submit these drafts automatically.

### Confirmed contact fields in the Disney private draft

The local Disney review resume now uses the **same profile-version-bound,
explicitly authorized** email/phone resolution as the application pipeline.
Missing, revoked or stale contact answers are omitted instead of being
invented; contact values are never included in Git-tracked source or test
fixtures. The private output remains a two-page review PDF, not an employer
submission. `provenance.contact_keys_inserted` records key names only.

### Disney exact-requisition preapplication gate (private, no submission)

`python3 -m app.disney_final_preflight` checks that the current saved Disney
job #398 is **Production Systems Engineer** and not the separately listed
Field Services requisition; confirms the locally generated draft is tied to
the present career profile, the two-page PDF contains selectable text and is
marked review-only, and verifies the presence of source-bound contact fields.
The resulting private `job_398_disney_preapplication_review.json` contains
only statuses, a PDF hash and unresolved review questions. It never authorizes
applications or claims that a public Disney careers listing means the employer
application backend is currently accepting completed submissions. Credentials,
production-media knowledge and on-call requirements still need human review.

### Disney review PDF integrity binding

The private Disney resume generator now records SHA-256 hashes of both the
rendered PDF and the original Markdown in its owner-only source JSON. Run
`python3 -m app.disney_final_preflight` to verify both hashes together with
career-profile provenance. A readable but substituted PDF, altered Markdown,
or older draft missing either digest fails integrity review and must be
regenerated. The hashes never authorize submission or prove the live employer
form accepts applications. No private PDF, JSON or contact value belongs in
Git history.

### Disney mandatory requirement matrix (private)

`python3 -m app.disney_requirement_matrix` matches carefully selected exact
phrases in the saved Disney job #398 description to stable, exact master-profile
fact IDs. It writes an owner-only `job_398_disney_requirements_review.json` in
the ignored private resume directory and identifies topics without evidence.
An overlap is **never** a qualification attestation, and the current Disney
requisition's live application availability is **unconfirmed**: the saved
English posting URL returned 404 and the formerly working localized URL
redirected to Disney's general careers page on December 1, 2026. Do not use
prior snapshots to assert the job is open. Re-verify exact requisition 10154340
before any attended submission. `app.disney_final_preflight` includes counts
and a digest of this local review, not private profile excerpts.

### Additional official ATS boards verified December 1, 2026

The daily discovery sources now include Kairos Power's official Greenhouse
board plus the verified official Ashby boards for 1mind and Specright.
The location parser accepts the explicit `Remote - US`, `Remote – US` and
`Remote (US)` variants without treating generic worldwide/remote locations as
U.S. eligible. The three live board APIs were individually probed before a
one-time import of newly discovered roles. Missing salaries remain UNKNOWN,
not estimated, verified or waived. Incoming jobs are preliminary discovery
leads only: job matching, qualification review, employer-site availability,
required answers and separate application authorization remain mandatory.

### Imported public ATS jobs: human-review shortlist

Run `python3 -m app.new_board_candidate_review` on Genesis to generate a
read-only, private shortlist of active jobs imported from the verified
**1mind**, **Specright** (Ashby) and **Kairos Power** (Greenhouse) feeds.
The report orders direct IT management and infrastructure roles ahead of
specialized positions, counts only literal work-area overlaps with existing
career evidence, and flags all unconfirmed salaries, qualifications and
current employer posting states. Overlap counts are **not** AI match scores,
proof of competence or application authorization. Unknown salaries retain the
$65,000 floor review gate; no employer applications are submitted.

### Specright and Kairos: private role-specific review resumes

`python3 -m app.verified_board_resume_review` generates **two owner-only,
two-page PDF drafts** and source-bound JSON sidecars for saved official ATS
jobs #433 (Specright IT Manager) and #422 (Kairos Power IT Systems
Administrator). Every professional bullet is an exact verified-profile fact
with role-scope and source-ID checks. Email/phone come only from current
profile-bound authorized answers. Drafts stay ignored under
`data/application_readiness/private_resume_drafts/`. Specright modern macOS
MDM, SSO/SCIM and audit scope and Kairos AWS-depth remain explicit manual
questions. The Kairos posting's California onsite pay range is **not** treated
as verified remote compensation; Specright has no confirmed listed salary.
An employer HTTP 200 does not establish application acceptance, approval or
candidate eligibility. No job scores or submission settings change.
