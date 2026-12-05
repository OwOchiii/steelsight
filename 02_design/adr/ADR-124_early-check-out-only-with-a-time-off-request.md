# ADR-124 — The face scanner checks out early only for a person with a time off request

**Status:** `Accepted`
**Date:** 2026-12-01
**Deciders:** Nguyen Vu An — Developer; Claude Code (Opus 5.5) — AI pair programmer
**Context tags:** #attendance #scanner #srs-deviation
**BR References:** SRS `BR-29`, `BR-32`, `BR-68`, workflow 1.2.12 ⭐ *CASE 2.0*

> Scope: SteelSight **detection app**, scanner cameras (`role = "scanner"`). Gate-line cameras are not changed.
> The ERP side is migration `V33__detection_sees_time_off_requests.sql` in the ERP repo.

---

## Context — Bối cảnh
Since commit `4dd362a` the scanner refuses a check-out before the end of the shift the person checked in to,
so that walking past the kiosk mid-shift doesn't end someone's shift. That also stopped a worker who had
asked for time off (WF 1.2.12) from checking out. The visit stayed open, was flagged Incomplete attendance
at 23:00, and needed a second ticket whose approval set the check-out to the shift end, a time the worker
wasn't on site.

SRS BR-29 alone would allow any scan 5 minutes after a check-in to be a check-out.

## Decision — Quyết định
Before the shift ends, the scanner checks out a person **only if they have a time off request for that shift
that is waiting (OPEN, IN_PROGRESS) or approved**. Everyone else is still refused, and the gate screen says
to send "Xin nghỉ phép" on the ERP and scan again. The check-out event carries `early: true`, and the gate
screen says the request is decided by the Admin.

Whether the time off is paid, unpaid or rejected (then **Về sớm không phép**, BR-32) stays the Admin's
decision in the ERP. The scanner only checks that a request exists.

- The ERP exposes `time_off_shift_ids(user_id)`, a `SECURITY DEFINER` function. The detection role still
  can't read the `ticket` table (ADR-110).
- The app loads those shifts every `TIME_OFF_REFRESH_SECONDS` (30 s). A refused early scan triggers an
  immediate reload, so a request sent at the gate works on the next scan.
- An ERP without V33 is detected once. The scanner then refuses every early check-out, as before.

## Consequences — Hệ quả
**Positive:** a worker with time off leaves with a real check-out time; the ERP computes paid hours and
time off from it; no Missing check-out ticket is needed. Accidental mid-shift check-outs stay blocked.

**Negative (trade-offs accepted):**
- Stricter than BR-29: a worker who leaves early without a request gets no check-out. The Admin should
  reject that person's Missing check-out explanation, because approving it sets the check-out to the
  shift end.
- A request sent while the laptop is offline isn't seen until it reconnects.
