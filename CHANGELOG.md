# Changelog

## 0.1.2

- Keep extracted content when a backend returns a redirected or canonical page URL. Fetch each URL concurrently
  within one batch deadline, preserving input order and per-page failures.

## 0.1.1

- Require WebRouter 0.17 and disable environment fallback for search and extraction, so backend credentials
  come only from the Hermes profile.
- Cover both routers with cross-profile isolation tests and document billing for profile chat-model keys.

## 0.1.0

- First release: a `webrouter` backend for Hermes's `web_search` and `web_extract` tools, keyless by default, with
  provider keys read through Hermes's profile-aware lookup.
