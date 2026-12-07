$! DFU.COM -- launcher for dfu.py (DFU subset, Phase 1) on OpenVMS
$! dfu.py lives in [.DFU] under the login directory; this file lives in
$! the login top directory so `@DFU` resolves when cwd is the top dir.
$! Usage (mode A, primary):
$!   $ DEFINE/NOLOG DFU_CLI_PARAMS "report SYS$SYSDEVICE:[MIKE.DIR]"
$!   $ @DFU
$! Usage (mode B, <=8 tokens; quote each token):
$!   $ @DFU "search" "SYS$SYSDEVICE:[MIKE]" "gh*.py"
$! DCL logicals are invisible to VMS Python os.environ (spike-verified),
$! so DFU.COM hands DFU_CLI_PARAMS and the original directory to dfu.py
$! via handoff files in [.DFU], read+deleted by dfu.py at start.
$! NOTE: multiline IF/ENDIF fails INVIFNEST in this session; single-line
$! IF..THEN/GOTO only. Exit codes survive mangled in $STATUS (severity
$! bits); success is full $STATUS low bits 1.
$ SET PROCESS/PARSE_STYLE=EXTENDED
$ SET NOON
$ user = F$EDIT(F$GETJPI("","USERNAME"),"TRIM,UPCASE")
$ dfu_dir = "SYS$SYSDEVICE:[" + user + ".DFU]"
$ found = F$SEARCH(dfu_dir + "DFU.PY")
$ IF found .EQS. "" THEN GOTO nofile
$ GOTO havefile
$ nofile:
$ WRITE SYS$ERROR "dfu: DFU.PY not found in ''dfu_dir' (deploy first)"
$ EXIT 2
$ havefile:
$ orig_dir = F$DIRECTORY()
$ IF F$SEARCH(dfu_dir + "dfu_cli_params.txt;*") .NES. "" THEN DELETE/NOLOG 'dfu_dir'dfu_cli_params.txt;*
$ IF F$SEARCH(dfu_dir + "dfu_original_dir.txt;*") .NES. "" THEN DELETE/NOLOG 'dfu_dir'dfu_original_dir.txt;*
$ OPEN/WRITE HF 'dfu_dir'dfu_original_dir.txt
$ WRITE HF "''orig_dir'"
$ CLOSE HF
$ IF F$LOGICAL("DFU_CLI_PARAMS") .EQS. "" THEN GOTO noparams
$ OPEN/WRITE PF 'dfu_dir'dfu_cli_params.txt
$ WRITE PF F$LOGICAL("DFU_CLI_PARAMS")
$ CLOSE PF
$ noparams:
$ SET DEFAULT 'dfu_dir'
$ MCR PYTHON$ROOT:[BIN]PYTHON.EXE "-u" "dfu.py" "''P1'" "''P2'" "''P3'" "''P4'" "''P5'" "''P6'" "''P7'" "''P8'"
$ dfu_status = $STATUS
$ SET NOON
$ SET DEFAULT 'orig_dir'
$ EXIT 'dfu_status'
