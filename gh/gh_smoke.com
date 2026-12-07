# gh_smoke.com -- INPUT FILE for vms_telnet_driver.py batch (macOS side).
# Do NOT upload to VMS and do NOT run with @GH-style DCL @ invocation.
# Lines starting with # and blank lines are skipped by the driver;
# every other line is sent to DCL as one command in a single login
# session, with $STATUS captured per line. Driver stops at the first
# FAIL unless --keep-going is given. No token text belongs in this file.
#
# Run:
#   /usr/bin/python3 /Users/mikewommack/vms-tooling/vms_telnet_driver.py \
#       batch /Users/mikewommack/vms-tooling/gh/gh_smoke.com
#
# Case 1: GH_CLI_PARAMS logical path (GH.COM mode A: python, no args).
# Proves caller logical reaches gh.py (os.environ) and is shlex-split.
# GH.COM deassigns the PROCESS logical after each run.
DEFINE/PROCESS GH_CLI_PARAMS "--version"
@GH
# Case 2: GH_CLI_PARAMS path, unauthenticated public API read.
DEFINE/PROCESS GH_CLI_PARAMS "api repos/mostangrymike/cms-git-push-test"
@GH
# Case 3: direct argv path (P1..P8, GH.COM mode B). Case 2's logical was
# deassigned by GH.COM, so mode B must run. Expected: version output.
@GH --version
