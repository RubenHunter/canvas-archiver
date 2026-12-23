# Security

Please report security problems privately with
[Report a vulnerability](https://github.com/RubenHunter/canvas-archiver/security/advisories/new).
Do not open a public issue.

Only the latest release gets fixes. This is a volunteer project, so there is no guaranteed
response time, but security reports go first.

## How your data is handled

- The app talks to your Canvas site and, if you use that step, to Google. Nothing else.
- The Canvas token stays in memory and is sent only to your Canvas site.
- The Google login is stored in your user settings folder, never in the archive.
- The UI listens only on your own computer and refuses requests from other websites.
