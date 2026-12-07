# Custom project workweeks and shutdowns

The network CLI and `POST /api/planning/network` share a single
whole-day calendar. Set `calendar.weekdays` to a recurring set of integers
from 0 (Monday) to 6 (Sunday) to change the default Monday–Friday
workweek. Set `calendar.shutdowns` to explicit ISO dates for holidays or
shutdowns. Every listed date is closed, even if its weekday is normally
working. The list order is irrelevant. To close an inclusive September
5–7 blackout, list September 5, 6, and 7 individually; two dates alone do
not define a range.

An HTTP/CLI regression uses a Monday–Thursday/Saturday calendar and
lists Saturday December 5 through Monday December 7, 2026 as closed.
Two days of staging begun Thursday December 3 occupy Thursday and the
next available working day, Tuesday December 8. The finish boundary is
Wednesday December 9, so receiving cannot occur before then even though
its release was Monday. Inspection released on Friday December 11 moves
to the normally working Saturday December 12 and finishes at Monday's
boundary, December 14. The December 7 required finish is not snapped,
so that scenario is seven calendar days late. Removing either working
date at the blackout's edges moves the upstream staging boundary earlier.

Tests verify rejection of a one-off working-date override and a shutdown
start/end object. One-off reopening, range syntax, shift times, and
multiple calendars are not supported. These checks do not establish
native scheduling application parity or interpret contract terms.
See [working date and deadline boundaries](SCHEDULE_CALENDAR_BOUNDARIES.md).
