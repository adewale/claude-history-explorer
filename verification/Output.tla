------------------------------ MODULE Output ------------------------------
EXTENDS Naturals, Sequences
CONSTANTS Writers, AtomicReplace, CanFail
VARIABLES phase, file
vars == <<phase, file>>

\* cli.py at c78e572, export:673-677, summary:748-752, story:792-796.
\* One regular file, independent handles, each payload fits in one flush.
Previous == <<"old">>
Payload(w) == IF w = "short" THEN <<"S">> ELSE <<"L", "L">>

Init == /\ phase = [w \in Writers |-> "ready"]
        /\ file = Previous

\* open(..., "w") truncates immediately. In the comparison design,
\* each writer opens a private temporary file in the same directory.
Open(w) ==
    /\ phase[w] = "ready"
    /\ phase' = [phase EXCEPT ![w] = "open"]
    /\ file' = IF AtomicReplace THEN file ELSE <<>>

\* Each handle writes at offset zero. A write does not truncate a longer
\* file. In the comparison, only the final atomic rename is visible.
Publish(w) ==
    /\ phase[w] = "open"
    /\ phase' = [phase EXCEPT ![w] = "done"]
    /\ file' = IF AtomicReplace \/ Len(file) <= Len(Payload(w))
               THEN Payload(w)
               ELSE Payload(w) \o SubSeq(file, Len(Payload(w)) + 1, Len(file))

\* An interruption after open, before any bytes reach the destination.
Fail(w) ==
    /\ CanFail
    /\ phase[w] = "open"
    /\ phase' = [phase EXCEPT ![w] = "failed"]
    /\ UNCHANGED file

Next == \E w \in Writers : Open(w) \/ Publish(w) \/ Fail(w)
Spec == Init /\ [][Next]_vars /\ WF_vars(Next)

TypeOK ==
    /\ phase \in [Writers -> {"ready", "open", "done", "failed"}]
    /\ Len(file) <= 2
    /\ \A i \in 1..Len(file) : file[i] \in {"old", "S", "L"}

Finished == \A w \in Writers : phase[w] \in {"done", "failed"}
EventuallyFinished == <>Finished
Completed == {w \in Writers : phase[w] = "done"}

\* Last-writer-wins is allowed. A hybrid file or an erased prior report
\* when all writers failed is not.
WholeReport == Finished =>
    IF Completed = {} THEN file = Previous
    ELSE file \in {Payload(w) : w \in Completed}
=============================================================================
