$! GH.COM -- launcher for gh.py (gh subset) on OpenVMS
$! gh.py lives in [.GH] under the login directory; this file lives in
$! the login top directory so `@GH` resolves when cwd is the top dir.
$! Absolute gh_dir avoids dependence on the caller's cwd.
$! NOTE: multiline IF/ENDIF blocks fail INVIFNEST in this session
$! (probe-verified); this file uses single-line IF..THEN/GOTO only.
$!
$! Usage (mode B, <=8 tokens; quote each token to preserve lowercase):
$!   $ @GH "repo" "view" "owner/repo"
$! Usage (mode A, any length; primary path):
$!   $ DEFINE/NOLOG GH_CLI_PARAMS "repo view owner/repo"
$!   $ @GH
$! DCL logicals are invisible to VMS Python os.environ (spike-verified),
$! so GH.COM hands GH_CLI_PARAMS and the original directory to gh.py
$! via handoff files in [.GH], which gh.py reads and deletes at start.
$! Token: python env GH_TOKEN/GITHUB_TOKEN, GH_TOKEN_FILE, or fixed
$! file gh_token.txt in [.GH] (delete it after use; never in argv/logs).
$! Exit codes 0/1/2 survive only as mangled VMS condition values in
$! $STATUS (spike-verified); test nonzero-vs-zero on the full $STATUS.
$ SET PROCESS/PARSE_STYLE=EXTENDED
$ SET NOON
$ user = F$EDIT(F$GETJPI("","USERNAME"),"TRIM,UPCASE")
$ gh_dir = "SYS$SYSDEVICE:[" + user + ".GH]"
$ found = F$SEARCH(gh_dir + "GH.PY")
$ IF found .EQS. "" THEN GOTO nofile
$ GOTO havefile
$ nofile:
$ WRITE SYS$ERROR "gh: GH.PY not found in ''gh_dir' (deploy first)"
$ EXIT 2
$ havefile:
$ orig_dir = F$DIRECTORY()
$ IF F$SEARCH(gh_dir + "gh_cli_params.txt;*") .NES. "" THEN DELETE/NOLOG 'gh_dir'gh_cli_params.txt;*
$ IF F$SEARCH(gh_dir + "gh_original_dir.txt;*") .NES. "" THEN DELETE/NOLOG 'gh_dir'gh_original_dir.txt;*
$ OPEN/WRITE HF 'gh_dir'gh_original_dir.txt
$ WRITE HF "''orig_dir'"
$ CLOSE HF
$ IF F$LOGICAL("GH_CLI_PARAMS") .EQS. "" THEN GOTO noparams
$ OPEN/WRITE PF 'gh_dir'gh_cli_params.txt
$ WRITE PF F$LOGICAL("GH_CLI_PARAMS")
$ CLOSE PF
$ noparams:
$ IF F$LOGICAL("SSL_CERT_FILE") .EQS. "" THEN DEFINE/NOLOG SSL_CERT_FILE "/curl$root/etc/ca-bundle.crt"
$ IF F$LOGICAL("GIT$ROOT") .EQS. "" THEN DEFINE/NOLOG/EXEC/TRANS=CONC GIT$ROOT SYS$SYSDEVICE:[SYS0.SYSCOMMON.GIT.]
$ SET DEFAULT 'gh_dir'
$ MCR PYTHON$ROOT:[BIN]PYTHON.EXE "-u" "gh.py" "''P1'" "''P2'" "''P3'" "''P4'" "''P5'" "''P6'" "''P7'" "''P8'"
$ gh_status = $STATUS
$ SET NOON
$ SET DEFAULT 'orig_dir'
$ EXIT 'gh_status'
