/*
 * vcurses.h -- minimal DEC Curses-compatible subset for Lynx on OpenVMS.
 *
 * Backend: termios + ANSI/VT100 escapes (no SMG$). Implements the API
 * surface Lynx 2.9.2 uses under __VMS_CURSES (see README.md).
 *
 * chtype contract: Lynx's LYCurses.h typedefs `char chtype` for VMS
 * before including <curses.h>; this header must therefore NOT typedef
 * chtype when building for Lynx on VMS. Standalone builds (tests, macOS)
 * define _VCURSES_STANDALONE to get `typedef unsigned int chtype`.
 */
#ifndef VCURSES_H
#define VCURSES_H

#include <stdio.h>

#ifdef _VCURSES_STANDALONE
typedef unsigned int chtype;
#endif

typedef struct _win WINDOW;

struct _win {
    int _curx, _cury;          /* cursor, DEC Curses field names */
    int _maxx, _maxy;          /* last valid col/row (DEC style) */
    int _begy, _begx;
    int _flags;
    unsigned int _attr;        /* current attribute state (vcurses) */
    unsigned int vc_cells;     /* placeholder to keep layout simple */
    void *vc_data;             /* vcwin_priv* */
};

/* attribute bits (internal positions; DEC-style usage via attron) */
#define A_NORMAL    0U
#define A_BOLD      (1U << 8)
#define A_DIM       (1U << 9)
#define A_REVERSE   (1U << 10)
#define A_UNDERLINE (1U << 11)
#define A_BLINK     (1U << 12)
#define A_COLOR     (7U << 16)
#define COLOR_PAIR(n) (((unsigned int)(n)) << 16)
#define PAIR_NUMBER(a) (((a) & A_COLOR) >> 16)

#define OK  0
#define ERR (-1)

extern WINDOW *stdscr;
extern WINDOW *curscr;
extern WINDOW *newscr;
extern int LINES;
extern int COLS;
extern int ESCDELAY;

#define TRUE  1
#define FALSE 0

/* key codes (internal consistency only; >255) */
#define KEY_MIN       256
#define KEY_UP        257
#define KEY_DOWN      258
#define KEY_LEFT      259
#define KEY_RIGHT     260
#define KEY_HOME      261
#define KEY_BACKSPACE 262
#define KEY_NPAGE     263
#define KEY_PPAGE     264
#define KEY_END       265
#define KEY_DC        266
#define KEY_IC        267
#define KEY_F1        268
#define KEY_F2        269
#define KEY_F3        270
#define KEY_F4        271
#define KEY_F5        272
#define KEY_F6        273
#define KEY_F7        274
#define KEY_F8        275
#define KEY_F9        276
#define KEY_F10       277
#define KEY_F11       278
#define KEY_F12       279
#define KEY_HELP      280
#define KEY_FIND      281
#define KEY_SELECT    282
#define KEY_CLEAR     283
#define KEY_MOUSE     284
#define KEY_RESIZE    285
#define KEY_BTAB      286
#define KEY_ENTER     287
#define KEY_SLEFT     288
#define KEY_SRIGHT    289
#define KEY_SF        290
#define KEY_SR        291
#define KEY_LL        292
#define KEY_EVENT     293
#define KEY_MAX       293

/* DEC Curses compatibility macros Lynx uses */
#define getyx(win, y, x)  do { (y) = (win)->_cury; (x) = (win)->_curx; } while (0)
#define getmaxyx(win, y, x) \
    do { (y) = (win)->_maxy + 1; (x) = (win)->_maxx + 1; } while (0)
#define getbegyx(win, y, x) \
    do { (y) = (win)->_begy; (x) = (win)->_begx; } while (0)
#define getparyx(win, y, x) \
    do { (y) = (win)->_cury; (x) = (win)->_curx; } while (0) /* unused fallback */

/* ACS fallback characters (plain ASCII rendering) */
#define ACS_ULCORNER '+'
#define ACS_URCORNER '+'
#define ACS_LLCORNER '+'
#define ACS_LRCORNER '+'
#define ACS_HLINE    '-'
#define ACS_VLINE    '|'
#define ACS_PLUS     '+'
#define ACS_TTEE     '+'
#define ACS_BTEE     '+'
#define ACS_LTEE     '+'
#define ACS_RTEE     '+'
#define ACS_BLOCK    '#'
#define ACS_BULLET   '*'
#define ACS_CKBOARD  '#'
#define ACS_LANTERN  '#'
#define ACS_DIAMOND  '+'
#define ACS_DEGREE   '\''
#define ACS_PLMINUS  '+'
#define ACS_BULLET_2 '*'

#ifdef __cplusplus
extern "C" {
#endif

WINDOW *initscr(void);
int endwin(void);
WINDOW *newwin(int nlines, int ncols, int begin_y, int begin_x);
WINDOW *derwin(WINDOW *parent, int nlines, int ncols, int begin_y, int begin_x);
WINDOW *subwin(WINDOW *parent, int nlines, int ncols, int begin_y, int begin_x);
WINDOW *dupwin(WINDOW *win);
WINDOW *newpad(int nlines, int ncols);
int delwin(WINDOW *win);
int mvwin(WINDOW *win, int begin_y, int begin_x);

int wrefresh(WINDOW *win);
int refresh(void);
int wnoutrefresh(WINDOW *win);
int pnoutrefresh(WINDOW *win, int pminrow, int pmincol,
                 int sminrow, int smincol, int smaxrow, int smaxcol);
int doupdate(void);
int wredrawln(WINDOW *win, int beg_line, int num_lines);
int touchline(WINDOW *win, int start, int count);
int touchwin(WINDOW *win);

int werase(WINDOW *win);
int erase(void);
int wclear(WINDOW *win);
int clear(void);
int wclrtoeol(WINDOW *win);
int clrtoeol(void);
int clearok(WINDOW *win, int bf);
int immedok(WINDOW *win, int bf);
int leaveok(WINDOW *win, int bf);
int scrollok(WINDOW *win, int bf);
int idlok(WINDOW *win, int bf);
int meta(WINDOW *win, int bf);
int keypad(WINDOW *win, int bf);

int move(int y, int x);
int wmove(WINDOW *win, int y, int x);
int getyx_dummy(void);

int waddch(WINDOW *win, chtype ch);
int mvwaddch(WINDOW *win, int y, int x, chtype ch);
int addch(chtype ch);
int mvaddch(int y, int x, chtype ch);
int waddstr(WINDOW *win, const char *str);
int mvwaddstr(WINDOW *win, int y, int x, const char *str);
int addstr(const char *str);
int mvaddstr(int y, int x, const char *str);
int waddnstr(WINDOW *win, const char *str, int n);
int mvwaddnstr(WINDOW *win, int y, int x, const char *str, int n);
int addnstr(const char *str, int n);
int mvaddnstr(int y, int x, const char *str, int n);
int wprintw(WINDOW *win, const char *fmt, ...);
int mvwprintw(WINDOW *win, int y, int x, const char *fmt, ...);
int printw(const char *fmt, ...);
int mvprintw(int y, int x, const char *fmt, ...);
int winsch(WINDOW *win, chtype ch);
int insch(chtype ch);
int mvinsch(int y, int x, chtype ch);
int wdelch(WINDOW *win);
int delch(void);
int mvdelch(int y, int x);
int winsertln(WINDOW *win);
int insertln(void);
int wdeleteln(WINDOW *win);
int deleteln(void);
int wscrl(WINDOW *win, int n);
int scroll(WINDOW *win, int n);
int winsdelln(WINDOW *win, int n);

int border(int ls, int rs, int ts, int bs, int tl, int tr, int bl, int br);
int wborder(WINDOW *win, chtype ls, chtype rs, chtype ts, chtype bs,
            chtype tl, chtype tr, chtype bl, chtype br);
int box(WINDOW *win, chtype verch, chtype horch);
int hline(WINDOW *win, chtype ch, int n);
int vline(WINDOW *win, chtype ch, int n);

int overlay(WINDOW *src, WINDOW *dst);
int overwrite(WINDOW *src, WINDOW *dst);
int copywin(WINDOW *src, WINDOW *dst, int sminrow, int smincol,
            int dminrow, int dmincol, int dmaxrow, int dmaxcol, int overlay_flag);

int attron(int a);
int attroff(int a);
int attrset(int a);
int wattron(WINDOW *win, int a);
int wattroff(WINDOW *win, int a);
int wattrset(WINDOW *win, int a);
int standout(void);
int standend(void);
int wstandout(WINDOW *win);
int wstandend(WINDOW *win);

int start_color(void);
int init_pair(short pair, short fg, short bg);
int pair_content(short pair, short *fg, short *bg);
int has_colors(void);
int can_change_color(void);
int wbkgd(WINDOW *win, chtype ch);
int bkgd(chtype ch);
int wbkgdset(WINDOW *win, chtype ch);
chtype bkgdset(chtype ch);
chtype getbkgd(WINDOW *win);

int raw(void);
int noraw(void);
int cbreak(void);
int nocbreak(void);
int noecho(void);
int echo(void);
int nonl(void);
int nl(void);
int nodelay(WINDOW *win, int bf);
int timeout(int delay);
int wtimeout(WINDOW *win, int delay);
int notimeout(WINDOW *win, int bf);
int halfdelay(int tenths);
int typeahead(int fd);

int getch(void);
int wgetch(WINDOW *win);
int mvgetch(int y, int x);
int ungetch(int ch);
int getstr(char *str);
int wgetstr(WINDOW *win, char *str);
int getnstr(char *str, int n);
int wgetnstr(WINDOW *win, char *str, int n);
int flushinp(void);

int def_prog_mode(void);
int reset_prog_mode(void);
int restart_curses(void);
int resetty(void);
int savetty(void);
int baudrate(void);
char *unctrl(int ch);
char erasechar(void);
int curs_set(int vis);
int mousemask(int newmask, int *oldmask);
int getmouse(void *mevent);

/* Test support (standalone builds): dump composed screen as text. */
int vcurses_dump_to_file(const char *path);

#ifdef __cplusplus
}
#endif

#endif /* VCURSES_H */
