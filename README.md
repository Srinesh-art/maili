# AIC RAISE Executive Email Intelligence

AI-assisted executive email intelligence using **Gmail (read-only)** and **Google Calendar**. The application classifies incoming messages, extracts commitments and meeting requests, checks calendar availability, and stores suggested replies for manual review.

## Integrations
- Gmail OAuth uses `gmail.readonly`; the app never sends, deletes, archives, labels, or marks messages read in Gmail.
- Google Calendar is used for availability checks and event creation when the corresponding calendar scopes are granted.
- Suggested replies are stored locally. Sending is disabled; copy a draft into Gmail manually if required.
- Gmail history polling is the fallback sync mechanism. Pub/Sub push requires a public HTTPS endpoint and a configured push subscription.

See [docs/SETUP.md](docs/SETUP.md) for Google Cloud setup.
