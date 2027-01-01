---- MODULE HistoryScan ----
EXTENDS Naturals

\* One file returned by Project.from_dir. Each complete, equal-sized line
\* is one valid message. File sizes are in units of a line, not bytes.
\* CommitAtEOF = FALSE models stats.py at c78e572. TRUE compares a policy
\* that skips missing opens and counts sessions and bytes only after EOF.
CONSTANTS MaxLines, CommitAtEOF
VARIABLES phase, present, lines, size, messages, classified, total
vars == <<phase, present, lines, size, messages, classified, total>>

Init == /\ phase = "listed" /\ present = TRUE /\ lines = 1
        /\ size = 0 /\ messages = 0 /\ classified = 0
        \* Project.session_count at discovery is 1, even if stat later fails.
        /\ total = IF CommitAtEOF THEN 0 ELSE 1

\* External writer appends a complete record.
AppendLine ==
    /\ present /\ phase \in {"listed", "sized", "reading"} /\ lines < MaxLines
    /\ lines' = lines + 1
    /\ UNCHANGED <<phase, present, size, messages, classified, total>>

\* External removal before open. An already-open file remains readable.
Remove ==
    /\ present /\ phase \in {"listed", "sized"}
    /\ present' = FALSE
    /\ UNCHANGED <<phase, lines, size, messages, classified, total>>

\* calculate_project_stats skips the file on a failed stat.
Stat ==
    /\ phase = "listed"
    /\ phase' = IF present THEN "sized" ELSE "done"
    /\ size' = IF present /\ ~CommitAtEOF THEN lines ELSE 0
    /\ UNCHANGED <<present, lines, messages, classified, total>>

\* parse_session opens the path separately from stat.
OpenFile ==
    /\ phase = "sized"
    /\ phase' = IF present THEN "reading" ELSE IF CommitAtEOF THEN "done" ELSE "error"
    /\ UNCHANGED <<present, lines, size, messages, classified, total>>

\* parse_session reads a record.
ReadLine ==
    /\ phase = "reading" /\ messages < lines
    /\ messages' = messages + 1
    /\ UNCHANGED <<phase, present, lines, size, classified, total>>

\* EOF freezes the data used by calculate_project_stats. Later appends
\* cannot change these observations. classified = main_sessions + agent_sessions.
Finish ==
    /\ phase = "reading" /\ messages = lines
    /\ phase' = "done" /\ classified' = 1
    /\ size' = IF CommitAtEOF THEN lines ELSE size
    /\ total' = 1
    /\ UNCHANGED <<present, lines, messages>>

Next == AppendLine \/ Remove \/ Stat \/ OpenFile \/ ReadLine \/ Finish
Spec == Init /\ [][Next]_vars /\ WF_vars(Next)
TypeOK == /\ phase \in {"listed", "sized", "reading", "done", "error"}
          /\ present \in BOOLEAN /\ lines \in 1..MaxLines
          /\ size \in 0..MaxLines /\ messages \in 0..lines
          /\ classified \in 0..1 /\ total \in 0..1

CountsAgree == phase = "done" => total = classified
SizeAgrees == phase = "done" => size = messages
NoAbort == phase /= "error"
Terminates == <>(phase \in {"done", "error"})
====
