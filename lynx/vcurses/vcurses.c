/*
 * vcurses.c -- minimal curses subset for Lynx on OpenVMS.
 * Backend: termios raw mode + ANSI/VT100 escape output.
 * See vcurses.h and README.md for scope and API notes.
 */
#include <string.h>
#include <stdlib.h>
#include <stdarg.h>
#include <unistd.h>

#include "vcurses.h"

#ifdef VMS
#include <termios.h>
#include <sys/types.h>
#include <socket.h>
#include <sys/ioctl.h>
static int vc_tcgetattr(int fd, struct termios *t)
{
    return ioctl(fd, TCGETS, t);
}
static int vc_tcsetattr(int fd, int act, const struct termios *t)
{
    (void)act;
    return ioctl(fd, TCSETS, (struct termios *)t);
}
#define tcgetattr vc_tcgetattr
#define tcsetattr vc_tcsetattr
#else
#include <termios.h>
#include <sys/ioctl.h>
#endif

typedef struct {
    unsigned int *cells;       /* alloc_lines x alloc_cols, char+attr<<8 */
    int alloc_lines, alloc_cols;
    unsigned int attr;         /* current attron state */
    unsigned int bkgd;         /* background cell (char + attr) */
    int scrollok_flag;
    int clearok_flag;
    int leaveok_flag;
    int keypad_on;
    int delay_ms;              /* -1 blocking, 0 poll, >0 timeout */
    int is_pad;
    WINDOW *parent;
    int poffy, poffx;          /* offset into parent (derwin/subwin) */
} vcpriv;

WINDOW *stdscr = 0;
WINDOW *curscr = 0;
WINDOW *newscr = 0;
int LINES = 24;
int COLS = 80;
int ESCDELAY = 25;

#define VC_ATTR_MASK 0xFFFFFF00U
#define VC_CHAR_MASK 0xFFU
#define VC_INVALID   0xFFFFFFFFU

static int vc_initialized = 0;
static int vc_isatty_out = 0;
static int vc_force_redraw = 1;
static struct termios vc_saved;
static int vc_have_saved = 0;
static struct termios vc_raw_saved;
static int vc_have_raw_saved = 0;
static WINDOW *vc_zorder[512];
static int vc_nzorder = 0;

struct refresh_entry {
    WINDOW *win;
    int src_y, src_x;
    int dst_y, dst_x;
    int h, w;
};
static struct refresh_entry vc_refresh[512];
static int vc_nrefresh = 0;
static unsigned int *vc_phys = 0; /* last emitted composite */

static int vc_pushback[64];
static int vc_npush = 0;

/* ---------- helpers ---------- */

static unsigned int vc_blank_cell(WINDOW *win)
{
    vcpriv *pr = (vcpriv *)win->vc_data;
    return (unsigned int)pr->bkgd;
}

static unsigned int *vc_cell_ptr(WINDOW *win, int y, int x)
{
    vcpriv *pr = (vcpriv *)win->vc_data;
    if (pr->parent) {
        return vc_cell_ptr(pr->parent, y + pr->poffy, x + pr->poffx);
    }
    if (y < 0 || x < 0 || y >= pr->alloc_lines || x >= pr->alloc_cols)
        return 0;
    return &pr->cells[y * pr->alloc_cols + x];
}

static void vc_fill_blank(WINDOW *win)
{
    vcpriv *pr = (vcpriv *)win->vc_data;
    int i, n = pr->alloc_lines * pr->alloc_cols;
    unsigned int blank = vc_blank_cell(win);
    if (pr->parent)
        return; /* shared buffer: parent owns backing */
    for (i = 0; i < n; i++)
        pr->cells[i] = blank;
}

static void vc_register(WINDOW *win)
{
    if (vc_nzorder < 512)
        vc_zorder[vc_nzorder++] = win;
}

static void vc_unregister(WINDOW *win)
{
    int i;
    for (i = 0; i < vc_nzorder; i++) {
        if (vc_zorder[i] == win) {
            memmove(&vc_zorder[i], &vc_zorder[i + 1],
                    (vc_nzorder - i - 1) * sizeof(WINDOW *));
            vc_nzorder--;
            return;
        }
    }
}

static void vc_raise(WINDOW *win)
{
    vc_unregister(win);
    vc_register(win);
}

static WINDOW *vc_new_common(int nlines, int ncols, int begy, int begx,
                             WINDOW *parent, int poffy, int poffx)
{
    WINDOW *win;
    vcpriv *pr;
    int i;

    if (nlines <= 0 || ncols <= 0)
        return 0;
    win = (WINDOW *)calloc(1, sizeof(WINDOW));
    pr = (vcpriv *)calloc(1, sizeof(vcpriv));
    if (!win || !pr) {
        free(win);
        free(pr);
        return 0;
    }
    pr->alloc_lines = nlines;
    pr->alloc_cols = ncols;
    pr->delay_ms = -1;
    pr->bkgd = (unsigned int)' ';
    pr->parent = parent;
    pr->poffy = poffy;
    pr->poffx = poffx;
    win->vc_data = pr;
    win->_begy = begy;
    win->_begx = begx;
    win->_maxy = nlines - 1;
    win->_maxx = ncols - 1;
    win->_cury = 0;
    win->_curx = 0;
    win->_attr = 0;
    win->_flags = 0;
    if (!parent) {
        pr->cells = (unsigned int *)malloc(
            sizeof(unsigned int) * (size_t)nlines * (size_t)ncols);
        if (!pr->cells) {
            free(win);
            free(pr);
            return 0;
        }
        for (i = 0; i < nlines * ncols; i++)
            pr->cells[i] = pr->bkgd;
    }
    vc_register(win);
    return win;
}

static int vc_to_cell(WINDOW *win, chtype ch, unsigned int *out)
{
    vcpriv *pr = (vcpriv *)win->vc_data;
    unsigned int cell;
#ifdef _VCURSES_STANDALONE
    cell = (unsigned int)ch;
#else
    cell = (unsigned int)(unsigned char)ch;
#endif
    cell |= (pr->attr & VC_ATTR_MASK);
    *out = cell;
    return OK;
}

static void vc_scroll_up(WINDOW *win, int n)
{
    vcpriv *pr = (vcpriv *)win->vc_data;
    int y, x;
    if (pr->parent) {
        /* scroll within subwindow view via cell moves (rare path) */
        for (y = 0; y < win->_maxy; y++)
            for (x = 0; x <= win->_maxx; x++) {
                unsigned int *dst = vc_cell_ptr(win, y, x);
                unsigned int *src = vc_cell_ptr(win, y + n, x);
                if (dst && src)
                    *dst = *src;
            }
        for (y = win->_maxy - n + 1; y <= win->_maxy; y++)
            for (x = 0; x <= win->_maxx; x++) {
                unsigned int *dst = vc_cell_ptr(win, y, x);
                if (dst)
                    *dst = vc_blank_cell(win);
            }
        return;
    }
    if (n >= pr->alloc_lines) {
        vc_fill_blank(win);
        return;
    }
    memmove(pr->cells, pr->cells + n * pr->alloc_cols,
            sizeof(unsigned int) * (size_t)(pr->alloc_lines - n)
            * (size_t)pr->alloc_cols);
    for (y = pr->alloc_lines - n; y < pr->alloc_lines; y++)
        for (x = 0; x < pr->alloc_cols; x++)
            pr->cells[y * pr->alloc_cols + x] = vc_blank_cell(win);
    (void)y;
    (void)x;
}

/* ---------- terminal mode ---------- */

static int vc_tty_fd = -1;

static void vc_set_raw(int on)
{
    struct termios tio;
    if (vc_tty_fd < 0)
        return;
    if (tcgetattr(vc_tty_fd, &tio) != 0)
        return;
    if (on) {
        if (!vc_have_saved) {
            vc_raw_saved = tio;
            vc_have_raw_saved = 1;
        }
        tio.c_iflag &= ~(BRKINT | ICRNL | INPCK | ISTRIP | IXON);
        tio.c_oflag &= ~(OPOST);
        tio.c_lflag &= ~(ECHO | ICANON | IEXTEN | ISIG);
        tio.c_cflag |= CS8;
        tio.c_cc[VMIN] = 1;
        tio.c_cc[VTIME] = 0;
    } else {
        if (vc_have_saved)
            tio = vc_saved;
        else {
            tio.c_lflag |= ICANON | ECHO;
            tio.c_oflag |= OPOST;
            tio.c_iflag |= ICRNL;
        }
    }
    tcsetattr(vc_tty_fd, TCSANOW, &tio);
}

static void vc_echo(int on)
{
    struct termios tio;
    if (vc_tty_fd < 0 || tcgetattr(vc_tty_fd, &tio) != 0)
        return;
    if (on)
        tio.c_lflag |= ECHO;
    else
        tio.c_lflag &= ~(ECHO);
    tcsetattr(vc_tty_fd, TCSANOW, &tio);
}

/* ---------- composite + emit ---------- */

static void vc_composite(unsigned int *phys)
{
    int i, e, y, x;
    /* start from blanks */
    for (i = 0; i < LINES * COLS; i++)
        phys[i] = (unsigned int)' ';
    for (e = 0; e < vc_nrefresh; e++) {
        struct refresh_entry *en = &vc_refresh[e];
        WINDOW *win = en->win;
        for (y = 0; y < en->h; y++) {
            for (x = 0; x < en->w; x++) {
                int sy = en->src_y + y, sx = en->src_x + x;
                int dy = en->dst_y + y, dx = en->dst_x + x;
                unsigned int *cell;
                if (dy < 0 || dx < 0 || dy >= LINES || dx >= COLS)
                    continue;
                cell = vc_cell_ptr(win, sy, sx);
                if (cell)
                    phys[dy * COLS + dx] = *cell;
            }
        }
    }
}

static void vc_emit_sgr(unsigned int attr, unsigned int *cur_attr)
{
    char buf[64];
    int first = 1;
    if (attr == *cur_attr)
        return;
    buf[0] = 0;
    strcat(buf, "\033[0");
    if (attr & A_BOLD)
        strcat(buf, ";1");
    if (attr & A_DIM)
        strcat(buf, ";2");
    if (attr & A_UNDERLINE)
        strcat(buf, ";4");
    if (attr & A_BLINK)
        strcat(buf, ";5");
    if (attr & A_REVERSE)
        strcat(buf, ";7");
    strcat(buf, "m");
    (void)first;
    fputs(buf, stdout);
    *cur_attr = attr;
}

static int vc_doupdate_emit(void)
{
    unsigned int *phys;
    int y, x;
    unsigned int cur_attr = 0xFFFFFFFFU;
    char seq[32];

    if (!vc_phys) {
        vc_phys = (unsigned int *)malloc(
            sizeof(unsigned int) * (size_t)LINES * (size_t)COLS);
        if (!vc_phys)
            return ERR;
        vc_force_redraw = 1;
    }
    phys = (unsigned int *)malloc(
        sizeof(unsigned int) * (size_t)LINES * (size_t)COLS);
    if (!phys)
        return ERR;
    vc_composite(phys);
    if (vc_isatty_out) {
        for (y = 0; y < LINES; y++) {
            int first = -1, last = -1;
            for (x = 0; x < COLS; x++) {
                unsigned int cell = phys[y * COLS + x];
                unsigned int old = vc_phys[y * COLS + x];
                if (vc_force_redraw || cell != old) {
                    if (first < 0)
                        first = x;
                    last = x;
                }
            }
            if (first < 0)
                continue;
            sprintf(seq, "\033[%d;%dH", y + 1, first + 1);
            fputs(seq, stdout);
            for (x = first; x <= last; x++) {
                unsigned int cell = phys[y * COLS + x];
                unsigned int ch = cell & VC_CHAR_MASK;
                vc_emit_sgr(cell & VC_ATTR_MASK, &cur_attr);
                fputc(ch ? (int)ch : ' ', stdout);
            }
            /* clear to end of line if trailing cells blanked */
            if (last < COLS - 1) {
                unsigned int cell = phys[y * COLS + last + 1];
                if ((cell & VC_CHAR_MASK) == ' ' && !vc_force_redraw) {
                    /* already emitted full span; nothing extra */
                }
            }
        }
        if (cur_attr != 0)
            fputs("\033[0m", stdout);
        if (stdscr && !((vcpriv *)stdscr->vc_data)->leaveok_flag) {
            sprintf(seq, "\033[%d;%dH", stdscr->_cury + 1,
                    stdscr->_curx + 1);
            fputs(seq, stdout);
        }
        fflush(stdout);
    }
    memcpy(vc_phys, phys, sizeof(unsigned int) * (size_t)LINES
           * (size_t)COLS);
    free(phys);
    vc_force_redraw = 0;
    vc_nrefresh = 0;
    return OK;
}

/* ---------- lifecycle ---------- */

WINDOW *initscr(void)
{
    const char *envlines, *envcols;
    vcpriv *pr;

    if (vc_initialized)
        return stdscr;
    vc_isatty_out = isatty(1);
    vc_tty_fd = isatty(0) ? 0 : -1;
    if (vc_tty_fd >= 0 && tcgetattr(vc_tty_fd, &vc_saved) == 0)
        vc_have_saved = 1;
#ifdef TIOCGWINSZ
    if (vc_isatty_out) {
        struct winsize ws;
        if (ioctl(1, TIOCGWINSZ, &ws) == 0 && ws.ws_row > 0
            && ws.ws_col > 0) {
            LINES = ws.ws_row;
            COLS = ws.ws_col;
        }
    }
#endif
    envlines = getenv("LINES");
    if (envlines && atoi(envlines) > 0)
        LINES = atoi(envlines);
    envcols = getenv("COLUMNS");
    if (envcols && atoi(envcols) > 0)
        COLS = atoi(envcols);
    if (LINES <= 0)
        LINES = 24;
    if (COLS <= 0)
        COLS = 80;

    stdscr = vc_new_common(LINES, COLS, 0, 0, 0, 0, 0);
    if (!stdscr)
        return 0;
    curscr = stdscr;
    newscr = stdscr;
    pr = (vcpriv *)stdscr->vc_data;
    pr->attr = 0;
    vc_initialized = 1;
    vc_set_raw(1);
    vc_echo(0);
    if (vc_isatty_out) {
        fputs("\033[H\033[2J\033[?25h", stdout);
        fflush(stdout);
    }
    vc_force_redraw = 1;
    return stdscr;
}

int endwin(void)
{
    if (vc_isatty_out) {
        fputs("\033[0m\033[?25h", stdout);
        fflush(stdout);
    }
    vc_set_raw(0);
    vc_echo(1);
    return OK;
}

int def_prog_mode(void)
{
    if (vc_tty_fd >= 0 && tcgetattr(vc_tty_fd, &vc_raw_saved) == 0)
        vc_have_raw_saved = 1;
    return OK;
}

int reset_prog_mode(void)
{
    if (vc_tty_fd >= 0 && vc_have_raw_saved)
        tcsetattr(vc_tty_fd, TCSANOW, &vc_raw_saved);
    return OK;
}

int restart_curses(void)
{
    vc_force_redraw = 1;
    if (vc_isatty_out)
        fputs("\033[H\033[2J", stdout);
    vc_set_raw(1);
    vc_echo(0);
    return OK;
}

int resetty(void)
{
    vc_set_raw(0);
    vc_echo(1);
    return OK;
}

int savetty(void)
{
    return def_prog_mode();
}

/* ---------- window creation ---------- */

WINDOW *newwin(int nlines, int ncols, int begin_y, int begin_x)
{
    if (nlines == 0)
        nlines = LINES - begin_y;
    if (ncols == 0)
        ncols = COLS - begin_x;
    return vc_new_common(nlines, ncols, begin_y, begin_x, 0, 0, 0);
}

WINDOW *newpad(int nlines, int ncols)
{
    WINDOW *win = vc_new_common(nlines, ncols, 0, 0, 0, 0, 0);
    if (win)
        ((vcpriv *)win->vc_data)->is_pad = 1;
    return win;
}

WINDOW *derwin(WINDOW *parent, int nlines, int ncols, int begin_y,
               int begin_x)
{
    WINDOW *win;
    if (!parent)
        return 0;
    win = vc_new_common(nlines, ncols, parent->_begy + begin_y,
                        parent->_begx + begin_x, parent, begin_y, begin_x);
    return win;
}

WINDOW *subwin(WINDOW *parent, int nlines, int ncols, int begin_y,
               int begin_x)
{
    if (!parent)
        return 0;
    return vc_new_common(nlines, ncols, begin_y, begin_x, parent,
                         begin_y - parent->_begy, begin_x - parent->_begx);
}

WINDOW *dupwin(WINDOW *win)
{
    WINDOW *copy;
    vcpriv *pr, *cp;
    int i, n;
    if (!win)
        return 0;
    copy = vc_new_common(win->_maxy + 1, win->_maxx + 1,
                         win->_begy, win->_begx, 0, 0, 0);
    if (!copy)
        return 0;
    pr = (vcpriv *)win->vc_data;
    cp = (vcpriv *)copy->vc_data;
    cp->attr = pr->attr;
    cp->bkgd = pr->bkgd;
    copy->_attr = win->_attr;
    copy->_cury = win->_cury;
    copy->_curx = win->_curx;
    n = (win->_maxy + 1) * (win->_maxx + 1);
    for (i = 0; i < n; i++) {
        unsigned int *src = vc_cell_ptr(win, i / (win->_maxx + 1),
                                        i % (win->_maxx + 1));
        if (src)
            cp->cells[i] = *src;
    }
    return copy;
}

int delwin(WINDOW *win)
{
    vcpriv *pr;
    int e;
    if (!win || win == stdscr)
        return ERR;
    pr = (vcpriv *)win->vc_data;
    for (e = vc_nrefresh - 1; e >= 0; e--) {
        if (vc_refresh[e].win == win) {
            memmove(&vc_refresh[e], &vc_refresh[e + 1],
                    (vc_nrefresh - e - 1) * sizeof(struct refresh_entry));
            vc_nrefresh--;
        }
    }
    vc_unregister(win);
    free(pr->cells);
    free(pr);
    free(win);
    return OK;
}

int mvwin(WINDOW *win, int begin_y, int begin_x)
{
    if (!win)
        return ERR;
    win->_begy = begin_y;
    win->_begx = begin_x;
    return OK;
}

/* ---------- refresh ---------- */

static int vc_enqueue(WINDOW *win, int sy, int sx, int dy, int dx,
                      int h, int w)
{
    struct refresh_entry *en;
    if (vc_nrefresh >= 512)
        return ERR;
    en = &vc_refresh[vc_nrefresh++];
    en->win = win;
    en->src_y = sy;
    en->src_x = sx;
    en->dst_y = dy;
    en->dst_x = dx;
    en->h = h;
    en->w = w;
    return OK;
}

int wnoutrefresh(WINDOW *win)
{
    if (!win)
        return ERR;
    return vc_enqueue(win, 0, 0, win->_begy, win->_begx,
                      win->_maxy + 1, win->_maxx + 1);
}

int wrefresh(WINDOW *win)
{
    if (wnoutrefresh(win) == ERR)
        return ERR;
    return vc_doupdate_emit();
}

int refresh(void)
{
    return wrefresh(stdscr);
}

int pnoutrefresh(WINDOW *win, int pminrow, int pmincol, int sminrow,
                 int smincol, int smaxrow, int smaxcol)
{
    if (!win)
        return ERR;
    return vc_enqueue(win, pminrow, pmincol, sminrow, smincol,
                      smaxrow - sminrow + 1, smaxcol - smincol + 1);
}

int doupdate(void)
{
    return vc_doupdate_emit();
}

int touchwin(WINDOW *win)
{
    if (!win)
        return ERR;
    vc_raise(win);
    vc_force_redraw = 1;
    return OK;
}

int touchline(WINDOW *win, int start, int count)
{
    (void)start;
    (void)count;
    return touchwin(win);
}

int wredrawln(WINDOW *win, int beg_line, int num_lines)
{
    (void)beg_line;
    (void)num_lines;
    return touchwin(win);
}

/* ---------- erase / clear ---------- */

int werase(WINDOW *win)
{
    vcpriv *pr;
    int y, x;
    if (!win)
        return ERR;
    pr = (vcpriv *)win->vc_data;
    if (pr->parent) {
        for (y = 0; y <= win->_maxy; y++)
            for (x = 0; x <= win->_maxx; x++) {
                unsigned int *c = vc_cell_ptr(win, y, x);
                if (c)
                    *c = vc_blank_cell(win);
            }
    } else {
        vc_fill_blank(win);
        pr->cells[0] = pr->cells[0]; /* silence -Wunused */
    }
    win->_cury = 0;
    win->_curx = 0;
    return OK;
}

int erase(void)
{
    return werase(stdscr);
}

int wclear(WINDOW *win)
{
    int rc = werase(win);
    if (win)
        touchwin(win);
    return rc;
}

int clear(void)
{
    return wclear(stdscr);
}

int wclrtoeol(WINDOW *win)
{
    int x;
    if (!win)
        return ERR;
    for (x = win->_curx; x <= win->_maxx; x++) {
        unsigned int *c = vc_cell_ptr(win, win->_cury, x);
        if (c)
            *c = vc_blank_cell(win);
    }
    return OK;
}

int clrtoeol(void)
{
    return wclrtoeol(stdscr);
}

int clearok(WINDOW *win, int bf)
{
    if (!win)
        return ERR;
    ((vcpriv *)win->vc_data)->clearok_flag = bf;
    if (bf)
        vc_force_redraw = 1;
    return OK;
}

int immedok(WINDOW *win, int bf)
{
    (void)bf;
    return win ? OK : ERR;
}

int leaveok(WINDOW *win, int bf)
{
    if (!win)
        return ERR;
    ((vcpriv *)win->vc_data)->leaveok_flag = bf;
    return OK;
}

int scrollok(WINDOW *win, int bf)
{
    if (!win)
        return ERR;
    ((vcpriv *)win->vc_data)->scrollok_flag = bf;
    return OK;
}

int idlok(WINDOW *win, int bf)
{
    (void)bf;
    return win ? OK : ERR;
}

int meta(WINDOW *win, int bf)
{
    (void)bf;
    return win ? OK : ERR;
}

int keypad(WINDOW *win, int bf)
{
    if (!win)
        return ERR;
    ((vcpriv *)win->vc_data)->keypad_on = bf;
    return OK;
}

/* ---------- cursor / output ---------- */

int wmove(WINDOW *win, int y, int x)
{
    if (!win || y < 0 || x < 0 || y > win->_maxy || x > win->_maxx)
        return ERR;
    win->_cury = y;
    win->_curx = x;
    return OK;
}

int getyx_dummy(void) { return ERR; }

int move(int y, int x)
{
    return wmove(stdscr, y, x);
}

static int vc_advance(WINDOW *win)
{
    vcpriv *pr = (vcpriv *)win->vc_data;
    win->_curx++;
    if (win->_curx > win->_maxx) {
        win->_curx = 0;
        win->_cury++;
        if (win->_cury > win->_maxy) {
            if (pr->scrollok_flag) {
                vc_scroll_up(win, 1);
                win->_cury = win->_maxy;
            } else {
                win->_cury = win->_maxy;
                win->_curx = win->_maxx;
            }
        }
    }
    return OK;
}

int waddch(WINDOW *win, chtype ch)
{
    unsigned int cell;
    unsigned int *dst;
    if (!win)
        return ERR;
    vc_to_cell(win, ch, &cell);
    dst = vc_cell_ptr(win, win->_cury, win->_curx);
    if (!dst)
        return ERR;
    if ((cell & VC_CHAR_MASK) == '\n') {
        win->_curx = 0;
        win->_cury++;
        if (win->_cury > win->_maxy) {
            vcpriv *pr = (vcpriv *)win->vc_data;
            if (pr->scrollok_flag) {
                vc_scroll_up(win, 1);
                win->_cury = win->_maxy;
            } else
                win->_cury = win->_maxy;
        }
        return OK;
    }
    if ((cell & VC_CHAR_MASK) == '\r') {
        win->_curx = 0;
        return OK;
    }
    if ((cell & VC_CHAR_MASK) == '\t') {
        do {
            *dst = vc_blank_cell(win);
            vc_advance(win);
            dst = vc_cell_ptr(win, win->_cury, win->_curx);
            if (!dst)
                break;
        } while ((win->_curx % 8) != 0);
        return OK;
    }
    *dst = cell;
    return vc_advance(win);
}

int addch(chtype ch)
{
    return waddch(stdscr, ch);
}

int mvwaddch(WINDOW *win, int y, int x, chtype ch)
{
    if (wmove(win, y, x) == ERR)
        return ERR;
    return waddch(win, ch);
}

int mvaddch(int y, int x, chtype ch)
{
    if (wmove(stdscr, y, x) == ERR)
        return ERR;
    return waddch(stdscr, ch);
}

int waddnstr(WINDOW *win, const char *str, int n)
{
    int i;
    if (!win || !str)
        return ERR;
    for (i = 0; str[i] && (n < 0 || i < n); i++)
        waddch(win, (chtype)(unsigned char)str[i]);
    return OK;
}

int waddstr(WINDOW *win, const char *str)
{
    return waddnstr(win, str, -1);
}

int mvwaddstr(WINDOW *win, int y, int x, const char *str)
{
    if (wmove(win, y, x) == ERR)
        return ERR;
    return waddstr(win, str);
}

int addstr(const char *str)
{
    return waddstr(stdscr, str);
}

int mvaddstr(int y, int x, const char *str)
{
    if (wmove(stdscr, y, x) == ERR)
        return ERR;
    return waddstr(stdscr, str);
}

int addnstr(const char *str, int n)
{
    return waddnstr(stdscr, str, n);
}

int mvwaddnstr(WINDOW *win, int y, int x, const char *str, int n)
{
    if (wmove(win, y, x) == ERR)
        return ERR;
    return waddnstr(win, str, n);
}

int mvaddnstr(int y, int x, const char *str, int n)
{
    if (wmove(stdscr, y, x) == ERR)
        return ERR;
    return waddnstr(stdscr, str, n);
}

int wprintw(WINDOW *win, const char *fmt, ...)
{
    char buf[2048];
    va_list ap;
    int n;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    n = (int)strlen(buf);
    return waddnstr(win, buf, n);
}

int printw(const char *fmt, ...)
{
    char buf[2048];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    return waddstr(stdscr, buf);
}

int mvwprintw(WINDOW *win, int y, int x, const char *fmt, ...)
{
    char buf[2048];
    va_list ap;
    if (wmove(win, y, x) == ERR)
        return ERR;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    return waddstr(win, buf);
}

int mvprintw(int y, int x, const char *fmt, ...)
{
    char buf[2048];
    va_list ap;
    if (wmove(stdscr, y, x) == ERR)
        return ERR;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    return waddstr(stdscr, buf);
}

int winsch(WINDOW *win, chtype ch)
{
    int x;
    unsigned int cell;
    if (!win)
        return ERR;
    vc_to_cell(win, ch, &cell);
    for (x = win->_maxx; x > win->_curx; x--) {
        unsigned int *dst = vc_cell_ptr(win, win->_cury, x);
        unsigned int *src = vc_cell_ptr(win, win->_cury, x - 1);
        if (dst && src)
            *dst = *src;
    }
    {
        unsigned int *dst = vc_cell_ptr(win, win->_cury, win->_curx);
        if (dst)
            *dst = cell;
    }
    return OK;
}

int insch(chtype ch)
{
    return winsch(stdscr, ch);
}

int mvinsch(int y, int x, chtype ch)
{
    if (wmove(stdscr, y, x) == ERR)
        return ERR;
    return winsch(stdscr, ch);
}

int wdelch(WINDOW *win)
{
    int x;
    if (!win)
        return ERR;
    for (x = win->_curx; x < win->_maxx; x++) {
        unsigned int *dst = vc_cell_ptr(win, win->_cury, x);
        unsigned int *src = vc_cell_ptr(win, win->_cury, x + 1);
        if (dst && src)
            *dst = *src;
    }
    {
        unsigned int *dst = vc_cell_ptr(win, win->_cury, win->_maxx);
        if (dst)
            *dst = vc_blank_cell(win);
    }
    return OK;
}

int delch(void)
{
    return wdelch(stdscr);
}

int mvdelch(int y, int x)
{
    if (wmove(stdscr, y, x) == ERR)
        return ERR;
    return wdelch(stdscr);
}

int winsertln(WINDOW *win)
{
    vcpriv *pr;
    int y, x;
    if (!win)
        return ERR;
    pr = (vcpriv *)win->vc_data;
    (void)pr;
    for (y = win->_maxy; y > win->_cury; y--)
        for (x = 0; x <= win->_maxx; x++) {
            unsigned int *dst = vc_cell_ptr(win, y, x);
            unsigned int *src = vc_cell_ptr(win, y - 1, x);
            if (dst && src)
                *dst = *src;
        }
    for (x = 0; x <= win->_maxx; x++) {
        unsigned int *dst = vc_cell_ptr(win, win->_cury, x);
        if (dst)
            *dst = vc_blank_cell(win);
    }
    return OK;
}

int insertln(void)
{
    return winsertln(stdscr);
}

int wdeleteln(WINDOW *win)
{
    int y, x;
    if (!win)
        return ERR;
    for (y = win->_cury; y < win->_maxy; y++)
        for (x = 0; x <= win->_maxx; x++) {
            unsigned int *dst = vc_cell_ptr(win, y, x);
            unsigned int *src = vc_cell_ptr(win, y + 1, x);
            if (dst && src)
                *dst = *src;
        }
    for (x = 0; x <= win->_maxx; x++) {
        unsigned int *dst = vc_cell_ptr(win, win->_maxy, x);
        if (dst)
            *dst = vc_blank_cell(win);
    }
    return OK;
}

int deleteln(void)
{
    return wdeleteln(stdscr);
}

int winsdelln(WINDOW *win, int n)
{
    int i;
    if (!win)
        return ERR;
    if (n > 0) {
        for (i = 0; i < n; i++)
            wdeleteln(win);
    } else if (n < 0) {
        for (i = 0; i < -n; i++)
            winsertln(win);
    }
    return OK;
}

int wscrl(WINDOW *win, int n)
{
    if (!win)
        return ERR;
    if (n > 0)
        vc_scroll_up(win, n);
    else if (n < 0) {
        /* scroll down: symmetric manual shift */
        int i;
        for (i = 0; i < -n; i++) {
            int y, x;
            for (y = win->_maxy; y > 0; y--)
                for (x = 0; x <= win->_maxx; x++) {
                    unsigned int *dst = vc_cell_ptr(win, y, x);
                    unsigned int *src = vc_cell_ptr(win, y - 1, x);
                    if (dst && src)
                        *dst = *src;
                }
            for (x = 0; x <= win->_maxx; x++) {
                unsigned int *dst = vc_cell_ptr(win, 0, x);
                if (dst)
                    *dst = vc_blank_cell(win);
            }
        }
    }
    return OK;
}

int scroll(WINDOW *win, int n)
{
    return wscrl(win, n);
}

/* ---------- borders / copy ---------- */

int wborder(WINDOW *win, chtype ls, chtype rs, chtype ts, chtype bs,
            chtype tl, chtype tr, chtype bl, chtype br)
{
    int y, x;
    unsigned int vch = ls ? (unsigned int)(unsigned char)ls : '|';
    unsigned int hch = ts ? (unsigned int)(unsigned char)ts : '-';
    unsigned int tlch = tl ? (unsigned int)(unsigned char)tl : '+';
    unsigned int trch = tr ? (unsigned int)(unsigned char)tr : '+';
    unsigned int blch = bl ? (unsigned int)(unsigned char)bl : '+';
    unsigned int brch = br ? (unsigned int)(unsigned char)br : '+';
    unsigned int rch = rs ? (unsigned int)(unsigned char)rs : '|';
    unsigned int bch = bs ? (unsigned int)(unsigned char)bs : '-';
    vcpriv *pr;
    unsigned int attr;
    if (!win)
        return ERR;
    pr = (vcpriv *)win->vc_data;
    attr = pr->attr & VC_ATTR_MASK;
    for (x = 0; x <= win->_maxx; x++) {
        unsigned int *c;
        c = vc_cell_ptr(win, 0, x);
        if (c) *c = hch | attr;
        c = vc_cell_ptr(win, win->_maxy, x);
        if (c) *c = bch | attr;
    }
    for (y = 0; y <= win->_maxy; y++) {
        unsigned int *c;
        c = vc_cell_ptr(win, y, 0);
        if (c) *c = vch | attr;
        c = vc_cell_ptr(win, y, win->_maxx);
        if (c) *c = rch | attr;
    }
    {
        unsigned int *c;
        c = vc_cell_ptr(win, 0, 0);
        if (c) *c = tlch | attr;
        c = vc_cell_ptr(win, 0, win->_maxx);
        if (c) *c = trch | attr;
        c = vc_cell_ptr(win, win->_maxy, 0);
        if (c) *c = blch | attr;
        c = vc_cell_ptr(win, win->_maxy, win->_maxx);
        if (c) *c = brch | attr;
    }
    return OK;
}

int border(int ls, int rs, int ts, int bs, int tl, int tr, int bl, int br)
{
    return wborder(stdscr, (chtype)ls, (chtype)rs, (chtype)ts,
                   (chtype)bs, (chtype)tl, (chtype)tr, (chtype)bl,
                   (chtype)br);
}

int box(WINDOW *win, chtype verch, chtype horch)
{
    return wborder(win, verch, verch, horch, horch, horch, horch, horch,
                   horch);
}

int hline(WINDOW *win, chtype ch, int n)
{
    int i;
    unsigned int cell;
    if (!win)
        return ERR;
    vc_to_cell(win, ch, &cell);
    for (i = 0; i < n && win->_curx <= win->_maxx; i++) {
        unsigned int *dst = vc_cell_ptr(win, win->_cury, win->_curx);
        if (dst)
            *dst = cell;
        win->_curx++;
    }
    return OK;
}

int vline(WINDOW *win, chtype ch, int n)
{
    int i;
    unsigned int cell;
    if (!win)
        return ERR;
    vc_to_cell(win, ch, &cell);
    for (i = 0; i < n && win->_cury <= win->_maxy; i++) {
        unsigned int *dst = vc_cell_ptr(win, win->_cury, win->_curx);
        if (dst)
            *dst = cell;
        win->_cury++;
    }
    return OK;
}

int copywin(WINDOW *src, WINDOW *dst, int sminrow, int smincol,
            int dminrow, int dmincol, int dmaxrow, int dmaxcol,
            int overlay_flag)
{
    int y, x;
    if (!src || !dst)
        return ERR;
    for (y = sminrow; y <= dmaxrow; y++) {
        for (x = smincol; x <= dmaxcol; x++) {
            int dy = dminrow + (y - sminrow);
            int dx = dmincol + (x - smincol);
            unsigned int *s, *d;
            if (dy > dst->_maxy || dx > dst->_maxx)
                continue;
            s = vc_cell_ptr(src, y, x);
            d = vc_cell_ptr(dst, dy, dx);
            if (!s || !d)
                continue;
            if (overlay_flag && (*s & VC_CHAR_MASK) == ' ')
                continue;
            *d = *s;
        }
    }
    return OK;
}

int overwrite(WINDOW *src, WINDOW *dst)
{
    return copywin(src, dst, 0, 0, dst->_begy - src->_begy,
                   dst->_begx - src->_begx, src->_maxy, src->_maxx, 0);
}

int overlay(WINDOW *src, WINDOW *dst)
{
    return copywin(src, dst, 0, 0, dst->_begy - src->_begy,
                   dst->_begx - src->_begx, src->_maxy, src->_maxx, 1);
}

/* ---------- attributes ---------- */

int wattron(WINDOW *win, int a)
{
    if (!win)
        return ERR;
    ((vcpriv *)win->vc_data)->attr |= ((unsigned int)a & VC_ATTR_MASK);
    win->_attr = ((vcpriv *)win->vc_data)->attr;
    return OK;
}

int wattroff(WINDOW *win, int a)
{
    if (!win)
        return ERR;
    ((vcpriv *)win->vc_data)->attr &= ~((unsigned int)a & VC_ATTR_MASK);
    win->_attr = ((vcpriv *)win->vc_data)->attr;
    return OK;
}

int wattrset(WINDOW *win, int a)
{
    if (!win)
        return ERR;
    ((vcpriv *)win->vc_data)->attr = ((unsigned int)a & VC_ATTR_MASK);
    win->_attr = ((vcpriv *)win->vc_data)->attr;
    return OK;
}

int attron(int a) { return wattron(stdscr, a); }
int attroff(int a) { return wattroff(stdscr, a); }
int attrset(int a) { return wattrset(stdscr, a); }
int standout(void) { return wattron(stdscr, A_REVERSE); }
int standend(void) { return wattroff(stdscr, A_REVERSE); }
int wstandout(WINDOW *win) { return wattron(win, A_REVERSE); }
int wstandend(WINDOW *win) { return wattroff(win, A_REVERSE); }

int start_color(void) { return OK; }
int init_pair(short pair, short fg, short bg)
{
    (void)pair; (void)fg; (void)bg;
    return ERR; /* mono: has_colors() is FALSE */
}
int pair_content(short pair, short *fg, short *bg)
{
    (void)pair; (void)fg; (void)bg;
    return ERR;
}
int has_colors(void) { return FALSE; }
int can_change_color(void) { return FALSE; }

int wbkgdset(WINDOW *win, chtype ch);
int wbkgd(WINDOW *win, chtype ch)
{
    vcpriv *pr;
    unsigned int cell;
    int y, x;
    if (!win)
        return ERR;
    pr = (vcpriv *)win->vc_data;
#ifdef _VCURSES_STANDALONE
    cell = (unsigned int)ch;
#else
    cell = (unsigned int)(unsigned char)ch | (pr->attr & VC_ATTR_MASK);
#endif
    pr->bkgd = cell;
    for (y = 0; y <= win->_maxy; y++)
        for (x = 0; x <= win->_maxx; x++) {
            unsigned int *c = vc_cell_ptr(win, y, x);
            if (c && (*c & VC_CHAR_MASK) == ' ')
                *c = cell;
        }
    return OK;
}

int bkgd(chtype ch) { return wbkgd(stdscr, ch); }

int wbkgdset(WINDOW *win, chtype ch)
{
    if (!win)
        return ERR;
    return wbkgd(win, ch);
}

chtype bkgdset(chtype ch)
{
    (void)ch;
    return (chtype)' ';
}

chtype getbkgd(WINDOW *win)
{
    if (!win)
        return (chtype)' ';
    return (chtype)((vcpriv *)win->vc_data)->bkgd;
}

/* ---------- modes ---------- */

int raw(void) { vc_set_raw(1); return OK; }
int noraw(void) { vc_set_raw(0); vc_echo(1); return OK; }
int cbreak(void) { vc_set_raw(1); vc_echo(1); return OK; }
int nocbreak(void) { vc_set_raw(0); return OK; }
int noecho(void) { vc_echo(0); return OK; }
int echo(void) { vc_echo(1); return OK; }
int nonl(void) { return OK; }
int nl(void) { return OK; }

int nodelay(WINDOW *win, int bf)
{
    if (!win)
        return ERR;
    ((vcpriv *)win->vc_data)->delay_ms = bf ? 0 : -1;
    return OK;
}

int timeout(int delay)
{
    if (stdscr)
        return wtimeout(stdscr, delay);
    return OK;
}

int wtimeout(WINDOW *win, int delay)
{
    if (!win)
        return ERR;
    ((vcpriv *)win->vc_data)->delay_ms = delay;
    return OK;
}

int notimeout(WINDOW *win, int bf)
{
    if (!win)
        return ERR;
    if (bf)
        ((vcpriv *)win->vc_data)->delay_ms = -1;
    return OK;
}

int halfdelay(int tenths)
{
    if (stdscr)
        return wtimeout(stdscr, tenths * 100);
    return OK;
}

int typeahead(int fd)
{
    (void)fd;
    return OK;
}

int baudrate(void) { return 9600; }
char erasechar(void) { return (char)127; }

char *unctrl(int ch)
{
    static char buf[3];
    unsigned char c = (unsigned char)ch;
    if (c < 32) {
        buf[0] = '^';
        buf[1] = (char)(c + 64);
        buf[2] = 0;
    } else if (c == 127) {
        buf[0] = '^';
        buf[1] = '?';
        buf[2] = 0;
    } else {
        buf[0] = (char)c;
        buf[1] = 0;
        buf[2] = 0;
    }
    return buf;
}

int curs_set(int vis)
{
    if (vc_isatty_out) {
        fputs(vis == 0 ? "\033[?25l" : "\033[?25h", stdout);
        fflush(stdout);
    }
    return vis == 0 ? 1 : 0;
}

int mousemask(int newmask, int *oldmask)
{
    (void)newmask;
    if (oldmask)
        *oldmask = 0;
    return 0;
}

int getmouse(void *mevent)
{
    (void)mevent;
    return ERR;
}

/* ---------- input ---------- */

static int vc_read_byte_timeout(int ms)
{
    /* returns byte 0..255, -2 timeout, -1 EOF/error */
    if (vc_npush > 0)
        return vc_pushback[--vc_npush];
    if (ms >= 0) {
        fd_set rf;
        struct timeval tv;
        int sel;
        if (vc_tty_fd < 0) {
            unsigned char c;
            ssize_t n = read(0, &c, 1);
            return n == 1 ? (int)c : -1;
        }
        FD_ZERO(&rf);
        FD_SET(0, &rf);
        tv.tv_sec = ms / 1000;
        tv.tv_usec = (ms % 1000) * 1000;
        sel = select(1, &rf, 0, 0, &tv);
        if (sel == 0)
            return -2;
        if (sel < 0)
            return -1;
    }
    {
        unsigned char c;
        ssize_t n = read(0, &c, 1);
        return n == 1 ? (int)c : -1;
    }
}

static int vc_push_ctrl(int ch)
{
    if (vc_npush < 64)
        vc_pushback[vc_npush++] = ch;
    return OK;
}

static int vc_parse_escape(int first_after_esc)
{
    int c2 = vc_read_byte_timeout(ESCDELAY);
    int c3, code = 27;
    if (c2 == -2 || c2 == -1)
        return 27;
    if (c2 == '[') {
        int num = 0, have_num = 0;
        while (1) {
            int c = vc_read_byte_timeout(10);
            if (c == -2 || c == -1)
                return 27;
            if (c >= '0' && c <= '9') {
                num = num * 10 + (c - '0');
                have_num = 1;
                continue;
            }
            if (c == ';') {
                /* modifier digits follow; consume to final */
                continue;
            }
            switch (c) {
            case 'A': code = KEY_UP; break;
            case 'B': code = KEY_DOWN; break;
            case 'C': code = KEY_RIGHT; break;
            case 'D': code = KEY_LEFT; break;
            case 'H': code = KEY_HOME; break;
            case 'F': code = KEY_END; break;
            case 'Z': code = KEY_BTAB; break;
            case '~':
                switch (num) {
                case 1: case 7: code = KEY_HOME; break;
                case 2: code = KEY_IC; break;
                case 3: code = KEY_DC; break;
                case 4: case 8: code = KEY_END; break;
                case 5: code = KEY_PPAGE; break;
                case 6: code = KEY_NPAGE; break;
                case 11: code = KEY_F1; break;
                case 12: code = KEY_F2; break;
                case 13: code = KEY_F3; break;
                case 14: code = KEY_F4; break;
                case 15: code = KEY_F5; break;
                case 17: code = KEY_F6; break;
                case 18: code = KEY_F7; break;
                case 19: code = KEY_F8; break;
                case 20: code = KEY_F9; break;
                case 21: code = KEY_F10; break;
                case 23: code = KEY_F11; break;
                case 24: code = KEY_F12; break;
                default: code = 27; break;
                }
                break;
            default:
                vc_push_ctrl(first_after_esc);
                vc_push_ctrl(c);
                if (have_num)
                    vc_push_ctrl('0' + (num % 10));
                return 27;
            }
            (void)have_num;
            return code;
        }
    }
    if (c2 == 'O') {
        c3 = vc_read_byte_timeout(ESCDELAY);
        switch (c3) {
        case 'A': return KEY_UP;
        case 'B': return KEY_DOWN;
        case 'C': return KEY_RIGHT;
        case 'D': return KEY_LEFT;
        case 'H': return KEY_HOME;
        case 'F': return KEY_END;
        case 'P': return KEY_F1;
        case 'Q': return KEY_F2;
        case 'R': return KEY_F3;
        case 'S': return KEY_F4;
        default:
            if (c3 >= 0)
                vc_push_ctrl(c3);
            vc_push_ctrl(c2);
            return 27;
        }
    }
    vc_push_ctrl(c2);
    return first_after_esc;
}

int wgetch(WINDOW *win)
{
    vcpriv *pr;
    int c;
    if (!win)
        return ERR;
    pr = (vcpriv *)win->vc_data;
    c = vc_read_byte_timeout(pr->delay_ms);
    if (c == -2)
        return ERR;
    if (c < 0)
        return ERR;
    if (c < 0)
        return ERR;
    if (c == 27 && pr->keypad_on)
        return vc_parse_escape(c);
    if (c == 27)
        return 27;
    if (pr->keypad_on) {
        if (c == 127)
            return KEY_BACKSPACE;
        if (c == '\r')
            return KEY_ENTER;
    }
    return c;
}

int getch(void)
{
    return wgetch(stdscr);
}

int mvgetch(int y, int x)
{
    if (wmove(stdscr, y, x) == ERR)
        return ERR;
    return wgetch(stdscr);
}

int ungetch(int ch)
{
    if (vc_npush < 64) {
        vc_pushback[vc_npush++] = ch;
        return OK;
    }
    return ERR;
}

int wgetnstr(WINDOW *win, char *str, int n)
{
    int i = 0;
    int echo_on = 1;
    if (!win || !str || n <= 0)
        return ERR;
    while (i < n - 1) {
        int c = wgetch(win);
        if (c == ERR)
            continue;
        if (c == '\n' || c == '\r' || c == KEY_ENTER)
            break;
        if (c == KEY_BACKSPACE || c == 127 || c == 8) {
            if (i > 0) {
                i--;
                if (echo_on && vc_isatty_out) {
                    fputs("\b \b", stdout);
                    fflush(stdout);
                }
            }
            continue;
        }
        if (c < 256) {
            str[i++] = (char)c;
            if (echo_on && vc_isatty_out) {
                fputc(c, stdout);
                fflush(stdout);
            }
        }
    }
    str[i] = 0;
    return OK;
}

int wgetstr(WINDOW *win, char *str)
{
    return wgetnstr(win, str, 1024);
}

int getstr(char *str)
{
    return wgetstr(stdscr, str);
}

int getnstr(char *str, int n)
{
    return wgetnstr(stdscr, str, n);
}

int flushinp(void)
{
    vc_npush = 0;
    return OK;
}

/* ---------- test dump ---------- */

int vcurses_dump_to_file(const char *path)
{
    unsigned int *phys;
    FILE *f;
    int y, x;
    if (!path)
        return ERR;
    phys = (unsigned int *)malloc(
        sizeof(unsigned int) * (size_t)LINES * (size_t)COLS);
    if (!phys)
        return ERR;
    /* composite stdscr + registered windows on top */
    vc_enqueue(stdscr, 0, 0, 0, 0, LINES, COLS);
    for (y = 0; y < vc_nzorder; y++) {
        WINDOW *win = vc_zorder[y];
        if (win != stdscr)
            vc_enqueue(win, 0, 0, win->_begy, win->_begx,
                       win->_maxy + 1, win->_maxx + 1);
    }
    vc_composite(phys);
    vc_nrefresh = 0;
    f = fopen(path, "w");
    if (!f) {
        free(phys);
        return ERR;
    }
    for (y = 0; y < LINES; y++) {
        for (x = 0; x < COLS; x++) {
            unsigned int ch = phys[y * COLS + x] & VC_CHAR_MASK;
            /* trim trailing spaces per line */
            if (ch == 0)
                ch = ' ';
            fputc((int)ch, f);
        }
        fputc('\n', f);
    }
    fclose(f);
    free(phys);
    return OK;
}
