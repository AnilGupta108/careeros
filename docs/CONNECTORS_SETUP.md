# GitHub and LinkedIn setup

Both connectors use each provider's official API with your consent. Credentials are stored in the encrypted local Vault and never shown again. Don't paste tokens or secrets into chat.

Every change on these platforms (profile edits, README commits, repository updates, posts) shows a confirmation first. The AI assistant only proposes actions; each one runs after you click **Approve** and then confirm.

On the GitHub, LinkedIn and Email pages, anything not yet set up shows a **guided setup card** with the exact links, a copy button for redirect URLs and an inline form. The admin account (the first account created on this computer) can save the client ID/secret right there; other roles see a message to ask the admin. Email also has an app-password option that needs no registration; see `MAIL_SETUP.md`.

## GitHub

Choose one of the following:

- **Personal access token (no app registration, shown first on the page).** Create a fine-grained token at <https://github.com/settings/personal-access-tokens/new> and paste it into the token form on the GitHub page, not into chat. Grant these permissions:
  - **Account → Profile:** read and write.
  - **Repository permissions, for the repos you choose:**
    - **Metadata:** read.
    - **Contents:** read and write, for README commits.
    - **Administration:** read and write, for descriptions and topics.
- **Sign in with GitHub (device flow).**
  1. Create an OAuth App at <https://github.com/settings/applications/new> and tick **Enable Device Flow**. Any homepage or callback URL is accepted, and no client secret is used.
  2. Paste the client ID into the setup card on the GitHub page (or **AI & APIs → GitHub & LinkedIn apps**, or set `CAREEROS_GITHUB_CLIENT_ID`).
  3. Click **Sign in with GitHub**, open the link and enter the code that is shown.
  4. The requested scopes are `read:user user public_repo`, or `repo` if you tick private repositories.

What you can do on the GitHub page:

- Edit your profile (name, bio up to 160 characters, company, location, website, hireable).
- Edit your profile README. If the `<login>/<login>` repository doesn't exist, it is created as a public repository.
- Edit repository descriptions, websites, topics and README files.
- Run the AI optimizer, which suggests a bio, profile README, descriptions and topics from your verified facts and your real repositories.

## LinkedIn

1. LinkedIn has no personal-token option: sign-in needs an app you register once. Create it at <https://www.linkedin.com/developers/apps/new>. It must be associated with a LinkedIn Page (a free placeholder page works).
2. Under **Products**, add **Sign In with LinkedIn using OpenID Connect** and **Share on LinkedIn**.
3. Under **Auth**, add the redirect URL `http://127.0.0.1:8765/api/linkedin/oauth/callback`. Use your own port or `CAREEROS_MAIL_REDIRECT_BASE` if you changed them; the exact value (with a copy button) is shown on the LinkedIn page.
4. Enter the client ID and the client secret in the setup card on the LinkedIn page (or **AI & APIs → GitHub & LinkedIn apps**). The secret is stored in the Vault as `linkedin:client_secret`.
5. On the **LinkedIn** page, click **Sign in with LinkedIn**. The requested scopes are `openid profile email w_member_social`.

The AI profile optimiser and post writer work without signing in; copy the results and paste them into LinkedIn.

What the LinkedIn API allows, as verified against Microsoft Learn's LinkedIn documentation (Getting Access, Share on LinkedIn and Posts API pages):

- **Allowed:** sign-in (name, email, picture) and publishing text posts as you. Posts use `POST /rest/posts` with `LinkedIn-Version` `202611`, which you can override with `CAREEROS_LINKEDIN_VERSION`.
- **Not allowed for self-serve apps:**
  - editing your profile
  - reading or sending messages
  - managing connections or invitations
  - reading your posts
  - job and Talent APIs

  These are partner-only or unavailable. LinkedIn's User Agreement also prohibits bots, scrapers and browser extensions that automate the site, so CareerOS doesn't do this.
- **Instead:** the AI profile optimizer writes a headline, About section, skills and experience bullets from your verified facts only. Each comes with a **Copy** button for you to paste into LinkedIn yourself.

Access tokens last about 60 days. Refresh tokens are only issued to approved partners, so you sign in again when the page shows "sign-in expired".

## Verification status

The GitHub and LinkedIn modules and routes are covered by mocked tests (`tests/test_github.py`, `tests/test_linkedin.py`, `tests/test_connectors.py`). Live sign-in, device flow, posting and commits have not been verified against real accounts by this project.
