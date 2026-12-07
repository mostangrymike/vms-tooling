#include <stdio.h>
#include <curses.h>

int main(void)
{
    WINDOW *win;
    initscr();
    noecho();
    mvaddstr(0, 0, "HELLO-DECC-CURSES");
    win = newwin(5, 20, 2, 5);
    box(win, 0, 0);
    waddstr(win, "INSIDE");
    refresh();
    wrefresh(win);
    endwin();
    printf("DECC-CURSES-DONE\n");
    return 0;
}
