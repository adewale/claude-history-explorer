---- MODULE Timeline ----
EXTENDS Naturals
CONSTANT KeepMinimum
VARIABLES remaining, first
vars == <<remaining, first>>

\* One top project, one session on each of three days. Project.from_dir
\* orders files by mtime, which need not match the sessions' start times.
Days == 1..3
Init == remaining = Days /\ first = 0

\* wrapped.detect_timeline_events folds an in-year session into projects_first_day.
Visit(day) ==
    /\ day \in remaining
    /\ remaining' = remaining \ {day}
    /\ first' = IF first = 0 \/ (KeepMinimum /\ day < first) THEN day ELSE first

Next == \E day \in Days : Visit(day)
Spec == Init /\ [][Next]_vars /\ WF_vars(Next)
TypeOK == remaining \subseteq Days /\ first \in 0..3
\* With room in the event budget the new_project event carries this day.
Earliest == remaining = {} => first = 1
Completes == <>(remaining = {})
====
