/* vcurses standalone test: draw box+text, read one key, dump screen. */
#include <stdio.h>
#include "vcurses.h"

int main(void)
{
    WINDOW *win;
    int y, x, ch;

    initscr();
    noecho();
    keypad(stdscr, TRUE);
    mvaddstr(0, 0, "HEADER");
    win = newwin(5, 20, 2, 5);
    box(win, 0, 0);
    mvwaddstr(win, 1, 1, "HELLO-VCURSES");
    wattron(win, A_BOLD);
    mvwaddstr(win, 2, 1, "BOLD");
    wattroff(win, A_BOLD);
    move(8, 0);
    getyx(stdscr, y, x);
    printw("YX=%d,%d", y, x);
    refresh();
    ch = getch();
    vcurses_dump_to_file("vcurses_dump.txt");
    {
        FILE *f = fopen("vcurses_dump.txt", "a");
        if (f) {
            fprintf(f, "KEY=%d\n", ch);
            fclose(f);
        }
    }
    endwin();
    printf("VCURSES-TEST-DONE key=%d\n", ch);
    return 0;
}
