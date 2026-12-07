/* SMG$ spike v6: print SMG error text via sys$getmsg. */
#include <stdio.h>
#include <string.h>
#include <descrip.h>
#include <smg$routines.h>
#include <starlet.h>

static unsigned long paste_id = 0;
static unsigned long disp_id = 0;

static void show_msg(const char *label, unsigned int code)
{
    char buf[256];
    unsigned short len = 0;
    unsigned long flags = 0; /* text only */
    struct dsc$descriptor desc;
    unsigned int st;
    memset(buf, 0, sizeof(buf));
    desc.dsc$w_length = sizeof(buf) - 1;
    desc.dsc$b_dtype = DSC$K_DTYPE_T;
    desc.dsc$b_class = DSC$K_CLASS_S;
    desc.dsc$a_pointer = buf;
    st = sys$getmsg(&code, &len, &desc, &flags);
    printf("[%s code=%u getmsg=%u len=%u msg=%s]\n", label, code, st, len,
           buf);
}

int main(void)
{
    unsigned int status;
    unsigned short rows = 10, cols = 40;
    unsigned short out_row = 1, out_col = 1;
    unsigned short put_row = 2, put_col = 3;
    unsigned long charset = 0, rendition = 0, height = 0, width = 0;
    unsigned long flags = 0;
    static const char text[] = "HELLO-SMG-SPIKE";
    struct dsc$descriptor text_desc;

    text_desc.dsc$w_length = (unsigned short)strlen(text);
    text_desc.dsc$b_dtype = DSC$K_DTYPE_T;
    text_desc.dsc$b_class = DSC$K_CLASS_S;
    text_desc.dsc$a_pointer = (char *)text;

    status = smg$create_pasteboard(&paste_id);
    printf("[create_pasteboard ret=%u paste=%lu]\n", status, paste_id);
    if (paste_id == 0)
        paste_id = status;
    status = smg$create_virtual_display(&rows, &cols, &disp_id, 0, 0, 0);
    printf("[create_virtual_display status=%u disp=%lu]\n", status, disp_id);
    status = smg$put_chars(disp_id, &text_desc, &put_row, &put_col,
                           &charset, &rendition, &height, &width, &flags);
    printf("[put_chars status=%u]\n", status);
    show_msg("put_chars", status);
    status = smg$paste_virtual_display(paste_id, disp_id,
                                       &out_row, &out_col);
    printf("[paste status=%u]\n", status);
    show_msg("paste", status);
    smg$delete_virtual_display(&disp_id);
    smg$delete_pasteboard(&paste_id);
    printf("[SMG-SPIKE-DONE]\n");
    return 0;
}
