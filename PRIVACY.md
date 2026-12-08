# Privacy Policy — ConTechsto Studios Publisher

**Last updated:** December 8, 2026

This Privacy Policy describes how **ConTechsto Studios Publisher** ("the Application", part of the `DocumentaryAnimation` project) accesses, uses, and protects Google user data when authenticating with the YouTube Data API v3.

## 1. Data Accessed
When you authorize the Application via Google OAuth 2.0, it requests only the minimum scopes required to publish and verify your videos:
- `https://www.googleapis.com/auth/youtube.upload` — to upload rendered videos, titles, descriptions, tags, and privacy settings to your selected YouTube channel.
- `https://www.googleapis.com/auth/youtube.readonly` — to verify the authenticated channel identity (`snippet` metadata such as channel title and custom handle) before publishing.

## 2. How Data Is Used
- OAuth access and refresh tokens are used **exclusively** to upload videos and read basic channel metadata on behalf of the authorized account owner.
- The Application does **not** collect, sell, rent, or share user data or tokens with any third parties.
- The Application does **not** use Google user data for advertising, profiling, or training AI/ML models.

## 3. Data Storage & Retention
- OAuth credentials and refresh tokens are stored **locally** on the operator's machine (`shared/credentials/`) and are excluded from version control (`.gitignore`).
- Tokens remain stored locally only while needed for automated publishing and can be deleted at any time.

## 4. Revoking Access
You can revoke the Application's access to your Google/YouTube account at any time from your Google Account security settings:
- https://myaccount.google.com/permissions

## 5. Contact
For questions or data-deletion requests, contact:
- **Email:** alamillamartinez.francisco@gmail.com
- **Repository:** https://github.com/sundiall/DocumentaryAnimation
