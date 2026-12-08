# Setup ? Google integrations

## Google Cloud OAuth
1. Create a Google Cloud project and configure the OAuth consent screen.
2. Enable the Gmail API and Google Calendar API.
3. Create an OAuth 2.0 Web application client.
4. Add `http://localhost:8000/api/v1/integrations/gmail/callback` and `http://localhost:8000/api/v1/integrations/google/callback` as authorized redirect URIs.
5. Configure `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GMAIL_REDIRECT_URI`, and `GOOGLE_REDIRECT_URI` in `.env`.
6. Keep `GMAIL_SCOPES=https://www.googleapis.com/auth/gmail.readonly`. Do not add Gmail send or modify scopes.
7. Configure the Google Calendar scopes required by your workflow.

## Gmail push notifications (optional)
Configure a Pub/Sub topic, grant the Gmail API service agent Publisher access, and create an authenticated HTTPS push subscription pointing to `/api/v1/webhooks/gmail/pubsub`. The webhook must be publicly reachable. Without push, the worker polls Gmail history periodically.

## Run locally
`docker compose up --build -d`
