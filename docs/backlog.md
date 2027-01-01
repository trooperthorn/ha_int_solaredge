# Backlog

- 2026-09-29: Verify against the live API with a real Site Access grant: that
  the paste step completes setup and reauthentication (users report that
  SolarEdge Connect does not echo `state`, see decisions.md 2026-12-14); that
  it tolerates `response_type` and `redirect_uri` on the authorize URL and
  whether the token endpoint checks `redirect_uri`; that repeated `types` parameters return
  meters and batteries; that `YEAR` energy from the installation date sums to
  the portal's lifetime figure; the meaning of the `PERCENTAGE_100` unit. Each
  is marked unverified in [protocol.md](protocol.md).
- 2026-09-29: Revoke the Site Access token on entry removal
  (`POST /v2/oauth2/revoke-token`).
- 2026-09-29: Consider importing hourly device energy as long-term statistics
  so device history survives an interval of several hours.
- 2026-12-31: Verify against a live site what the inventory returns as an
  optimizer's `name`, and that an optimizer alert carries the optimizer's
  serial. Both are marked unverified in [protocol.md](protocol.md).
- 2026-09-29: Read `x-ratelimit-remaining-minute` into a diagnostic value
  once live responses confirm the header is sent on success, not only on 429.
