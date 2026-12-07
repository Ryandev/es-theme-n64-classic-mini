/*
 * tool:sdl-answer (system AC-S04, docs/ports.md): answers a program's SDL message boxes with
 * their Enter-key default, without showing them, and logs each one to stderr.
 *
 * 2 Ship 2 Harkinian converts the owner's ROM into its .o2r only after two message boxes
 * ("Generate one now?", "Use this rom?"), both defaulting to Yes, and takes no ROM on its command
 * line. Setup preloads this library (LD_PRELOAD) for that one run, so the conversion needs nobody
 * at the console. The game loads SDL2 as a shared library, so these definitions come first.
 *
 * Built by `frontend/run bundle` with `gcc -shared -fPIC`; it uses only stdio.
 */
#include <stdint.h>
#include <stdio.h>

/* SDL2's SDL_MessageBoxButtonData and SDL_MessageBoxData (SDL_messagebox.h), field for field. */
typedef struct {
    uint32_t flags;
    int buttonid;
    const char *text;
} Button;

typedef struct {
    uint32_t flags;
    void *window;
    const char *title;
    const char *message;
    int numbuttons;
    const Button *buttons;
    const void *colorScheme;
} MessageBox;

enum { RETURNKEY_DEFAULT = 0x1 }; /* SDL_MESSAGEBOX_BUTTON_RETURNKEY_DEFAULT */

int SDL_ShowMessageBox(const MessageBox *box, int *buttonid) {
    int pick = box->numbuttons > 0 ? box->buttons[0].buttonid : 0;
    const char *label = box->numbuttons > 0 ? box->buttons[0].text : "";
    for (int i = 0; i < box->numbuttons; i++) {
        if (box->buttons[i].flags & RETURNKEY_DEFAULT) {
            pick = box->buttons[i].buttonid;
            label = box->buttons[i].text;
        }
    }
    fprintf(stderr, "sdl-answer: \"%s\": %s -> %s\n", box->title, box->message, label);
    if (buttonid) {
        *buttonid = pick;
    }
    return 0;
}

int SDL_ShowSimpleMessageBox(uint32_t flags, const char *title, const char *message,
                             void *window) {
    (void)flags;
    (void)window;
    fprintf(stderr, "sdl-answer: \"%s\": %s -> OK\n", title, message);
    return 0;
}
