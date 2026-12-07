# Working dates, release dates and due boundaries

The local procurement network planner uses one calendar. A project start
or activity release on a closed day moves to the next working date.
A finish-to-start successor cannot start before an upstream activity's
finish boundary. A zero-duration activity is a milestone *at* its
working start boundary; it does not consume a working day. Negative and
fractional durations are not accepted.

A positive-duration activity occupies a half-open interval. One workday
starting Friday finishes at the next working boundary, Monday on an
ordinary workweek, or Tuesday if Monday is a shutdown. This is a
handoff boundary, not the last date on which work was performed.

`required_finish` is compared directly to that **exclusive finish
boundary** and is never snapped to the next working date. In the Friday /
Monday-shutdown example, a Monday boundary requirement is one calendar
day late; a Tuesday boundary requirement is met. An inclusive
end-of-Friday contractual deadline is a different convention. Do not
enter that date directly as `required_finish` without a reviewed
translation into the planner's boundary convention. The planner does
not resolve acceptance time-of-day, shared calendars, billing-day
conventions, or contract interpretation.

The input schema states these conventions. Coverage includes a real local
CLI replay of the Friday, Sunday release, Monday shutdown and Tuesday
handoff case; a leap-day zero-duration example; and 32 seeded synthetic
graphs with varying workweek masks, shutdowns, releases, durations and
deadlines. An independently enumerated working-day grid gives expected
earliest dates. For latest starts, an exhaustive forward oracle postpones
one activity at a time to find the latest feasible date without exceeding
the original completion. The tests also verify that moving a release
later cannot improve the scenario finish. These are exact checks for
the supplied graph family, not real world calendar or contract validation.
