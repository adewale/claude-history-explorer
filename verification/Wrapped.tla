---- MODULE Wrapped ----
EXTENDS Naturals
\* wrapped.py at c78e572. One qualifying session per project, equal scores,
\* stable top-session order. File 1 has only "ok" messages, file 2 only
\* "error" messages. Both start with 2 lines. Changes can occur between
\* complete parses, never inside one parse. No whole-corpus snapshot assumed.
CONSTANTS N, SameStem, Changes, Capture
VARIABLES scanned, emitted, disk, counts, paths, rows
vars == <<scanned, emitted, disk, counts, paths, rows>>
Files == 1..N
Stem(i) == IF SameStem THEN 1 ELSE i

\* Projection of the eight values: second quarter and error rate (percent).
\* Counts 2 and 3 have distinct quarters. Missing file uses the fallback.
Shape(i, n) ==
    IF n = 0 THEN <<50, 10>>
    ELSE <<IF n = 2 THEN 0 ELSE 100, IF i = 1 THEN 0 ELSE 100>>

Init == /\ scanned = 0 /\ emitted = 0
        /\ disk = [i \in Files |-> 2]
        /\ counts = [i \in Files |-> 0]
        /\ paths = [i \in Files |-> 0]
        /\ rows = [i \in Files |-> <<>>]

\* generate_wrapped_story_v3 records the first parse's metadata and
\* indexes the path by filename stem. Only this thread touches the index.
\* Capture stores the first parse's shape with its row at this point.
Scan ==
    LET i == scanned + 1 IN
    /\ scanned < N
    /\ scanned' = i
    /\ counts' = [counts EXCEPT ![i] = disk[i]]
    /\ paths' = [paths EXCEPT ![Stem(i)] = i]
    /\ rows' = IF Capture THEN [rows EXCEPT ![i] = Shape(i, disk[i])] ELSE rows
    /\ UNCHANGED <<emitted, disk>>

\* External append of one complete message (3) or removal (0) after scan.
Change(i, n) ==
    /\ i <= scanned /\ emitted < N /\ disk[i] = 2
    /\ disk' = [disk EXCEPT ![i] = n]
    /\ UNCHANGED <<scanned, emitted, counts, paths, rows>>

\* get_top_session_fingerprints reopens the indexed path and pairs its
\* shape with earlier metadata. Capture reuses the saved row instead.
Fingerprint ==
    LET i == emitted + 1 IN
    /\ scanned = N /\ emitted < N
    /\ emitted' = i
    /\ rows' = IF Capture THEN rows
               ELSE LET p == paths[Stem(i)] IN [rows EXCEPT ![i] = Shape(p, disk[p])]
    /\ UNCHANGED <<scanned, disk, counts, paths>>

Next == Scan \/ Fingerprint \/ (\E i \in Files, n \in Changes : Change(i, n))
Spec == Init /\ [][Next]_vars /\ WF_vars(Next)
TypeOK == /\ scanned \in 0..N /\ emitted \in 0..scanned
          /\ disk \in [Files -> {0, 2, 3}]
          /\ counts \in [Files -> {0, 2}]
          /\ paths \in [Files -> 0..N]
          /\ rows \in [Files -> ({<<>>} \cup ({0, 50, 100} \X {0, 10, 100}))]
SameSessionAndVersion == \A i \in 1..emitted : rows[i] = Shape(i, counts[i])
Terminates == <>(emitted = N)
====
