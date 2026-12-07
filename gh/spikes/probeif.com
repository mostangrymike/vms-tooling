$ SET PROCESS/PARSE_STYLE=EXTENDED
$ SET NOON
$ SAY :== "WRITE SYS$OUTPUT"
$ SAY "=== A multiline if false"
$ x = "hello"
$ IF x .EQS. "bye"
$   SAY "inside-if-should-not-print"
$ ENDIF
$ SAY "=== B single-line if-then goto"
$ IF x .EQS. "bye" THEN GOTO skipb
$ SAY "nobranch"
$ skipb:
$ SAY "=== C open/write"
$ OPEN/WRITE HF SYS$SYSDEVICE:[MIKE.GH]test_handoff.txt
$ WRITE HF "hello-handoff"
$ CLOSE HF
$ SAY "=== D fsearch if"
$ f = F$SEARCH("SYS$SYSDEVICE:[MIKE.GH]GH.PY")
$ SAY "found=''f'"
$ IF f .EQS. ""
$   SAY "notfound"
$ ENDIF
$ SAY "=== probes done"
$ EXIT
