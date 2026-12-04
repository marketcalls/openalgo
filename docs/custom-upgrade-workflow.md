# Maintaining your customized OpenAlgo

## Current baseline

- Official repository: https://github.com/marketcalls/openalgo
- Base commit: `4d9249160` (OpenAlgo 2.0.3.5).
- Current feature branch: `feature/combined-premium-charts`.
- Custom version metadata: `combined-premium-version.json`.
- GitHub destination and commit author: awaiting account setup.

## First publication

1. Preserve a local source snapshot before staging changes.
2. Review changed files, including research and strategy code, before publication.
3. Configure a repository-local author name and GitHub no-reply email.
4. Commit selected source, tests and documentation. Do not use `git add .` blindly.
5. Create a repository under your account. Preserve OpenAlgo's license and notices.
6. Rename the official remote to `upstream`; set `origin` to your repository.
7. Push your custom branch, then establish the tested custom baseline as `main`.
8. Tag the verified baseline and push the tag.

## Feature routine

Start each feature from your tested `main` on `feature/descriptive-name`.
Commit small completed changes; push regularly for an off-machine copy.
Review a pull request before merging to `main`. Record custom release changes
and the official upstream version. Tag verified releases; never move published tags.

## Upgrade routine

1. Save all work and push the current tested version. Create a rollback tag.
2. Back up databases using a consistent database backup or with the app stopped.
   Include `.env`, encryption keys and other private configuration in a protected
   local backup outside GitHub. A source snapshot is not an application-data backup.
3. Export browser chart settings where supported. Browser local storage is not Git.
4. Fetch `upstream` and its tags; review the chosen stable release's migration notes.
5. Create `upgrade/<release>` in an isolated checkout from your custom `main`.
6. Merge the release tag. Resolve conflicts while preserving custom functionality.
7. Install locked dependencies and build. Use a separate test database and port;
   do not run migrations on the live database during evaluation.
8. Verify login, data, chart studies/settings, index switching, expiry rollover,
   strike shifts, timeframes and fullscreen. Use sandbox trading for order checks.
9. Merge the tested upgrade, tag it, and schedule the live migration with backups.

Rollback requires the previous code/dependencies AND a compatible database backup
if migrations changed the database. Do not assume reverting code reverses migrations.

Keep custom modules isolated where practical. Shared chart-engine changes still
require compatibility checks with each upstream release.
