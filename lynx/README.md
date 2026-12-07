# Lynx 2.9.2 for OpenVMS x86-64

Upstream [Lynx 2.9.2](https://lynx.invisible-island.net/) (31 May 2024) built
natively on OpenVMS V9.2-3 x86_64. The VSI freeware kit ships only a 2004
`2.8.6dev.8` with Alpha/IA64 binaries and no x86-64 image, so this is a fresh
build of current upstream.

- Patched source tree: `vms-tooling/lynx/build/lynx292/` (this repo)
- Patches against pristine upstream: `vms-tooling/lynx/vms-patches.diff`
- Verified image copy: `vms-tooling/lynx/bin/LYNX.EXE`
- On VMS: `SYS$SYSDEVICE:[MIKE.LYNX.LYNX292]`
- Built image: `SYS$SYSDEVICE:[MIKE.LYNX.LYNX292.SRC]LYNX.EXE`
- Verified: `Lynx Version 2.9.2 (31 May 2024)`, HTTP and HTTPS fetch over the
  network and from a local server, `-dump` rendering, certificate rejection.

## Prerequisites

- VSI C (DECC) compiler.
- TCP/IP Services, `SYS$LIBRARY:TCPIP$IPC_SHR.EXE` (sockets).
- VSI SSL3 kit (OpenSSL 3.0.18), including its shareable images and headers.
- Generated character-translation headers in `src/chrtrans` (see below).

The build uses the system `<curses.h>`; the VSI C runtime (`DECC$SHR`) provides
working curses, so no SMG$/ncurses/vcurses is needed.

## Build

MMS with the UCX + DEC C macros:

```
$ SET DEFAULT SYS$SYSDEVICE:[MIKE.LYNX.LYNX292]
$ MMS/MACRO=(UCX=1,DEC_C=1)          ! from src/, builds LYNX.EXE
```

Note: on this system MMS has no default `.C.OBJ` inference rule for the WWW
library (`%MMS-F-GWKNOPRN`). Build the whole tree with the two DCL drivers
instead, which compile each module explicitly and then link:

```
$ @SYS$SYSDEVICE:[MIKE.LYNX]WWWBUILD.COM    ! 36 modules -> WWWLIB.OLB
$ @SYS$SYSDEVICE:[MIKE.LYNX]SRCBUILD.COM    ! 45 modules -> LYNX.EXE
```

Both scripts are kept in this directory (`lynx/wwwbuild.com`,
`lynx/srcbuild.com`) and must sit in `[MIKE.LYNX]` on the VMS side.

The character-translation headers must exist first. If `src/chrtrans/*.h` is
missing, generate it from the `MAKEUCTB` helper:

```
$ MAKEUCTB := $SYS$SYSDEVICE:[...]MAKEUCTB
$ MAKEUCTB X.TBL
```

Notes:

- `MMS_ARCHNAME` is empty on this system, so the architecture conditionals in
  `src/descrip.mms` never match; the x86-64 choices are made unconditional.
- The MMS inference rules can report a spurious "update-check" failure for
  `WWWLib.olb`. Use the DCL drivers above; the library is complete (all 36
  modules).
- To rebuild a single WWW module (e.g. after editing it) and relink:

```
$ SET DEFAULT SYS$SYSDEVICE:[MIKE.LYNX.LYNX292.WWW.LIBRARY.IMPLEMENTATION]
$ CC/PREFIX=ALL/NOMEMBER/DEFINE=(ACCESS_AUTH,LYNX_X86_64=1,UCX,__VMS_CURSES,USE_SSL,USE_OPENSSL_INCL,USE_X509_SUPPORT) -
     /NOLIST/OBJECT=HTTCP/Include=([],[---],[---.SRC]) HTTCP.c
$ LIBRARY/REPLACE/OBJECT WWWLIB.OLB HTTCP.OBJ
$ SET DEFAULT SYS$SYSDEVICE:[MIKE.LYNX.LYNX292.SRC]
$ MMS/MACRO=(UCX=1,DEC_C=1)
```

## HTTPS support

TLS is OpenSSL 3.0.18 from the installed VSI SSL3 kit, linked as shareable
images. No source port was needed: Lynx's existing `USE_OPENSSL_INCL` path in
`WWW/Library/Implementation/HTTP.c` compiles against the VSI headers.

Build configuration:

- `WWW/Library/vms/descrip.mms`: `EXTRADEFINES` adds
  `USE_SSL, USE_OPENSSL_INCL, USE_X509_SUPPORT`.
- `src/descrip.mms`: `COMPILER_DEF` adds `USE_SSL,USE_OPENSSL_INCL`; the link
  line appends `sys$disk:[]sslshr.opt/opt`.
- `src/sslshr.opt` (new file, linked into the image):

```
SYS$SHARE:SSL3$LIBSSL_SHR32/SHARE
SYS$SHARE:SSL3$LIBCRYPTO_SHR32/SHARE
```

Use the `*SHR32` images with the compiler's default 32-bit pointers. Do not add
`/POINTER_SIZE=64`: that pairs with the non-32 shareable images and the
resulting Lynx dies in `parse_arg` with an `ACCVIO`.

Certificates: point `SSL_CERT_FILE` at a PEM CA bundle (OpenSSL reads this
logical itself; Lynx's `SSL_CERT_FILE` config setting is GnuTLS-only). This
build was verified with the Mozilla bundle (113 certificates):

```
$ DEFINE SSL_CERT_FILE SYS$SYSDEVICE:[MIKE.LYNX]CACERT.PEM
```

To fail closed without an interactive prompt (for batch/`-dump` use), put this
in a config file and pass it with `-cfg=`:

```
FORCE_SSL_PROMPT:no
```

`FORCE_SSL_PROMPT` is config-file only; there is no `-force_ssl_prompt`
command-line option.

## The functional fix: `HTDoRead` infinite recursion

`www_tcp.h` defaults `NETREAD` to `HTDoRead(...)`. For VMS + `UCX` with DECC the
header never remaps `NETREAD` to the raw `read()`. `HTDoRead`'s non-UNIX branch
therefore called `NETREAD(...)` — that is, itself — recursing until the stack
overflowed and the process died with a deterministic `%SYSTEM-F-ACCVIO` at the
stack guard page:

```
%SYSTEM-F-ACCVIO, access violation, reason mask=05, virtual address=000000007ACA4000 ...
```

Every network fetch crashed on the first socket read this way; local-file dumps
did not, because they never reach `HTDoRead`.

Fix (`WWW/Library/Implementation/HTTCP.c`, in `HTDoRead`): the non-UNIX branch
now calls `SOCKET_READ` (the raw read), matching the existing UNIX branch:

```c
#else /* UNIX */
	/*
	 * Read raw data from the socket.  On VMS/UCX with DECC, NETREAD
	 * expands to HTDoRead(), so calling NETREAD here would recurse into
	 * this function and overflow the stack; use SOCKET_READ (raw read).
	 */
	result = SOCKET_READ(fildes, (char *) buf, nbyte);
#endif /* !UNIX */
```

## Other VMS build adaptations

These are configuration/compatibility edits, not behaviour changes:

- `src/descrip.mms`: unconditional x86-64 architecture block (`TOPT`,
  `MODEL_DEF=LYNX_X86_64=1`), removed `/decc`, `WWWLIB` path, SSL defines and
  `sslshr.opt` on the link line.
- `WWW/Library/VMS/descrip.mms`: include paths
  (`/Include=([-.Implementation],[---.src],[---])`), `EXTRADEFINES = ACCESS_AUTH`
  plus the `USE_SSL`/OpenSSL defines.
- `src/sslshr.opt`: new option file linking the OpenSSL shareable images.
- `www_tcp.h`: UCX include order; `SOCKET_ERRNO`.
- Renamed the C identifier `readonly` to `readonly_` across `src/*.[ch]` and
  `WWW/Library/Implementation/*.[ch]`, because `/Prefix=All` cannot combine with
  the `readonly` keyword.
- Removed `_DECC_V4_SOURCE` so the `off_t`-bearing `soc_` struct fields resolve.

## Usage

Lynx takes its URL as a program argument, which VMS `RUN` does not pass, so the
command is a foreign-command symbol. It is installed system-wide (see below):

```
$ LYNX "https://example.com/"   ! full screen
$ LYNX -dump "https://example.com/"
$ GZIP --version
```

## System-wide installation

Files live in `SYS$COMMON:[LYNX]` (world read/execute):

```
LYNX.EXE     3.32MB  console browser
GZIP.EXE      190KB  VSI freeware GNU gzip 1.5b (x86)
LYNX.CFG      160KB  Lynx configuration
CACERT.PEM    185KB  Mozilla CA bundle
```

Two system files are edited:

- `SYS$MANAGER:SYLOGIN.COM` — in the `MODE_NETWORK` section (which interactive,
  batch and network logins all fall through):

```
$ LYNX :== $SYS$COMMON:[LYNX]LYNX.EXE
$ GZIP :== $SYS$COMMON:[LYNX]GZIP.EXE
```

  `SYLOGIN.COM` must be world-readable, `(RWD,RWD,R,R)`. With the stock
  `(RWD,RWD,R,)` the login process cannot read it, its definitions are silently
  skipped, and `LYNX`/`GZIP` are undefined at the prompt.

- `SYS$MANAGER:SYLOGICALS.COM` — site-wide config and CA locations:

```
$ DEFINE/SYSTEM/EXECUTIVE_MODE/NOLOG LYNX_CFG SYS$COMMON:[LYNX]LYNX.CFG
$ DEFINE/SYSTEM/EXECUTIVE_MODE/NOLOG SSL_CERT_FILE SYS$COMMON:[LYNX]CACERT.PEM
```

`lynx.cfg` points the decompressor at the installed image:

```
GZIP_PATH:MCR SYS$COMMON:[LYNX]GZIP.EXE
PREFERRED_ENCODING:GZIP
```

`MCR` is used so decompression works without a DCL symbol, in both interactive
and `NETWORK`-mode sessions. Without gzip, set `PREFERRED_ENCODING:NONE` or
pages served compressed fail with `Error uncompressing temporary file`.

The logicals take effect at the next boot, or immediately with:

```
$ SET PROCESS/PRIVILEGE=(SYSNAM,CMKRNL)
$ DEFINE/SYSTEM/EXECUTIVE_MODE/NOLOG LYNX_CFG SYS$COMMON:[LYNX]LYNX.CFG
$ DEFINE/SYSTEM/EXECUTIVE_MODE/NOLOG SSL_CERT_FILE SYS$COMMON:[LYNX]CACERT.PEM
```

To remove: delete `SYS$COMMON:[LYNX]`, remove the two symbol lines from
`SYLOGIN.COM`, and the two `DEFINE` lines from `SYLOGICALS.COM`. The build tree
is still at `[MIKE.LYNX.LYNX292.SRC]`.

## Interactive (full-screen) mode

The binary is a normal curses Lynx: full-screen, arrow-key navigation, link
numbers, help, search and history all work on a VT100/ANSI character terminal.
Verified live through an interactive SSH login at 80x24 over a VT100 terminal.

Two VMS-specific requirements:

- Start it from an **interactive** login. `LOGIN.COM` runs
  `SET TERMINAL/INQUIRE` (plus `/LINE_EDITING/INSERT`), which is what makes the
  terminal a proper VT100. `ssh host "command"` runs in `NETWORK` mode, skips
  those settings, and has no terminal device — curses cannot start there.
- **gzip**: the base system has none, so the VSI freeware GZIP 1.5b x86
  image is installed as `SYS$COMMON:[LYNX]GZIP.EXE`. `lynx.cfg` sets

```
GZIP_PATH:MCR SYS$COMMON:[LYNX]GZIP.EXE
PREFERRED_ENCODING:GZIP
```

  `MCR` is used so decompression works without a DCL symbol, in both
  interactive and `NETWORK`-mode sessions. Without gzip, set
  `PREFERRED_ENCODING:NONE` or pages served compressed fail with
  `Error uncompressing temporary file`.

```
$ ssh user@host                 ! interactive, not "ssh host command"
$ LYNX "https://example.com/"   ! full screen; q to quit
```

Colour is monochrome: this build uses the VMS curses interface without
`COLOR_CURSES`, so bold/reverse/underline are used for emphasis.

## Verification (live, on the target)

```
$ LYNX -dump "http://127.0.0.1/"      ! local web server -> "It works!"
$ LYNX -dump "http://example.com/"    ! external host, HTTP 200
$ LYNX -dump "https://example.com/"   ! TLSv1.3, HTTP 200
$ LYNX -dump "https://curl.se/"       ! TLSv1.3, HTTP 200
$ LYNX -version                        ! Lynx 2.9.2, SSL-MM 1.4.1, OpenSSL 3.0.18
```

All fetches rendered content and returned HTTP 200; no `ACCVIO`.

Certificate checking was verified both ways:

- `SSL_CERT_FILE` pointing at the Mozilla bundle: `example.com` and `curl.se`
  verify and dump normally.
- A bundle containing only an unrelated self-signed CA: `example.com` is
  rejected with `unable to get local issuer certificate` and no content.
- `https://self-signed.badssl.com/` and `https://expired.badssl.com/` are
  rejected (`self-signed certificate`, `certificate has expired`).

## Known limitations

- Interactive screen mode works on a real VT100/ANSI terminal (verified over an
  interactive SSH login). The line-mode automation console cannot drive a
  full-screen terminal, so `-dump` remains the scriptable path.
- Colour is monochrome (no `COLOR_CURSES` in this build); emphasis uses
  bold/reverse/underline.
- The CA bundle is a file the administrator must install and keep current;
  `SYS$COMMON:[LYNX]CACERT.PEM` is a copy of the Mozilla bundle.
