# Hand-off: publish generated FedRAMP OSCAL content to registry.oscal.io

## Summary

Add a publisher step to the FedRAMP OSCAL generator. It logs in to the OSCAL Content Registry with a dedicated email/password contributor account, uploads the generated catalog(s) and profiles, and points each profile's import at its catalog's registry URL. It must run without a browser on an Ubuntu CLI and in a GitHub Actions workflow.

Key facts:

- The registry has no API keys or machine-to-machine login yet. The owner plans to add them later, with no set date.
- Write calls are authenticated with an Auth0 session cookie, `appSession`, not a bearer token. The cookie lasts 24 hours.
- The script gets the cookie by doing the normal email/password login over plain HTTP with `requests.Session`. Do not use browser automation.
- `POST /api/upload` returns the document's registry ID (`content-uuid`). Profiles must import catalogs by that ID, so upload order matters.
- The user accepts the risk that the site owner may change the login page and break the login step.

## 1. Registry API (from https://docs.oscal.io/docs/api-reference)

Base URL: `https://registry.oscal.io`

| Purpose | Call | Auth | Result |
|---|---|---|---|
| Upload, auto-detect model | `POST /api/upload`, JSON body (`{"catalog": {...}}`) or multipart field `file` | Cookie | 201 created / 200 updated, body `{"content-uuid", "model-type", "title", "action"}` |
| Create or update by ID | `PUT /api/v1/{model}/{content-uuid}`, JSON body | Cookie | 201 created / 204 updated, no body |
| Get document | `GET /api/v1/{model}/{content-uuid}` | Public | OSCAL JSON |
| List documents | `GET /api/v1/{model}` | Public | List of `content-uuid`, `title`, `self`, ... |
| List versions | `GET /api/v1/{model}/{content-uuid}/versions` | Cookie | Versions, newest first |

- `{model}` values: `catalogs`, `profiles`, `component-definitions`, `system-security-plans`, `assessment-plans`, `assessment-results`, `plans-of-action-and-milestones`.
- Errors: 400, 401 (`{"status-code": 401, "message": "Authentication required"}`), 403 (not the owner), 409 (ID mismatch on PUT), 415, 422.
- Only the owner can update a document. Every update creates a new numbered version.
- JSON only. Size limit is stated as 10 MB on one page and about 50 MB on another; assume 10 MB.
- The docs are inconsistent about the list response shape: a bare array in one place, `{"documents": [...]}` in another. Handle both.

## 2. Login

The login flow:

1. `GET https://registry.oscal.io/auth/login` redirects to the Auth0 login page at `https://auth.oscal.io/u/login?state=...`.
2. That page has one form with fields `username` and `password`, plus a hidden `state` field.
3. The form posts back to the same URL. On success, Auth0 redirects to the registry callback, which sets `appSession`. Large cookies may be split into `appSession.0`, `appSession.1`, and so on. `requests` handles this.

Ignore the "Continue with Google" button and the "Sign up" link. The script must use the email/password account only.

Reference implementation (not yet tested against the live site):

```python
import requests
from html.parser import HTMLParser
from urllib.parse import urljoin

REGISTRY = "https://registry.oscal.io"


class _LoginForm(HTMLParser):
    """Collect the action and inputs of the first <form> on the page."""

    def __init__(self):
        super().__init__()
        self.action, self.fields, self._inside = None, {}, False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form" and self.action is None:
            self.action, self._inside = attrs.get("action", ""), True
        elif tag == "input" and self._inside and attrs.get("name"):
            self.fields[attrs["name"]] = attrs.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self._inside = False


def login(email: str, password: str) -> requests.Session:
    session = requests.Session()
    session.headers["User-Agent"] = "fedramp-oscal-publisher/1.0"

    page = session.get(f"{REGISTRY}/auth/login", timeout=30)
    page.raise_for_status()
    if "captcha" in page.text.lower():
        raise RuntimeError("Login page requires a CAPTCHA; cannot log in unattended.")

    form = _LoginForm()
    form.feed(page.text)
    data = {**form.fields, "username": email, "password": password, "action": "default"}
    result = session.post(urljoin(page.url, form.action or page.url), data=data, timeout=30)
    result.raise_for_status()

    if not any(c.name.startswith("appSession") for c in session.cookies):
        raise RuntimeError(f"Login failed; stopped at {result.url.split('?')[0]}")
    return session
```

Rules for the login code:

- Read credentials from environment variables `OSCAL_REGISTRY_EMAIL` and `OSCAL_REGISTRY_PASSWORD`. Never hard-code, log or print them, or the cookie.
- If Auth0 shows a CAPTCHA or bot check, fail with a clear message. Do not try to get around it.
- Log in once per run. The 24-hour session is long enough for one run.

## 3. Publish flow

1. Log in.
2. Upload the two catalogs (or whatever the base documents are) with `POST /api/upload`. Record each `content-uuid`.
3. In each profile that imports one of them, set `profile.imports[].href` to `https://registry.oscal.io/api/v1/catalogs/{content-uuid}`. Do the same for profiles that import other profiles, using `/api/v1/profiles/{content-uuid}`.
4. Upload the profiles in dependency order. A profile that another profile imports goes first.
5. Print a summary: file, model type, `content-uuid`, action (created/updated) and the document URL.
6. Exit non-zero on any failure. Do not upload profiles if a catalog upload failed.

## 4. Open questions to settle first

Look at the generator code before writing the publisher, and confirm these with the user:

1. **How the registry picks `content-uuid`.** The docs say it comes from the document metadata, or from the root `uuid`. If it is the root `uuid` and the generator makes a new one each run, every run creates new registry documents instead of new versions. If the generator sets a stable ID the registry uses, the import hrefs are known before upload and step 3 gets simpler. Test with one upload and compare the returned `content-uuid` to the document's `uuid` and metadata.
2. **The import href format.** The docs do not say what href a profile should use for a registry catalog. `/api/v1/catalogs/{content-uuid}` is an inference from the GET path. Confirm a `GET` on it returns the raw OSCAL catalog JSON.
3. **Re-runs.** Decide whether each run should update existing registry documents (new versions) or create new ones. Updating needs a stable `content-uuid` and the same owner account.
4. **Which file imports which.** Map the generator's outputs to their import dependencies.

## 5. GitHub Actions

- Store `OSCAL_REGISTRY_EMAIL` and `OSCAL_REGISTRY_PASSWORD` as repository secrets and pass them as environment variables to the publish step only.
- Auth0 may block or challenge logins from GitHub's data-center IP addresses. Test the login from a runner early. If it is blocked, run the publisher from the user's Ubuntu machine instead.
- Trigger it manually (`workflow_dispatch`) at first, not on every push.

## 6. Success criteria and checks

1. `--check-login` command → verify: it logs in, makes one authenticated read-only request (`GET /auth/profile` if the registry offers it, else `GET .../versions` on a document the account owns), and prints only "login OK" or the failure reason. The user runs this, not the agent, so the password stays in the user's shell.
2. Catalog upload → verify: the response has a `content-uuid`, and the public `GET /api/v1/catalogs/{content-uuid}` returns the same catalog.
3. Import rewrite → verify: every profile import href points at an uploaded document's registry URL, and the profiles still pass OSCAL schema validation.
4. Profile upload → verify: each profile `GET`s back from the registry with the rewritten href.
5. Second run → verify: it behaves as decided in open question 3, with no duplicate documents.
6. GitHub Actions run → verify: the workflow finishes and the secrets never appear in the log.

## 7. Context

- The registry operator knows the user and plans proper API keys later, with no set date. When they arrive, only `login()` should need to change, so keep it in one function.
- The API docs mention an Auth0 machine-to-machine client (Client Credentials flow) for production use, but none exists for users today, and the registry currently accepts only the session cookie for writes.
