#include "controllers.h"

/* Controller B: policy.md Part 3, copied rule for rule. */
command_t controller_b(const record_t *r)
{
    bool tv = r->has_t && -400 <= r->t10 && r->t10 <= 800;
    bool hv = r->has_h && 0 <= r->h10 && r->h10 <= 1000;
    bool lv = r->has_l && 0 <= r->l10 && r->l10 <= 1000;
    bool ov = r->has_occ;

    bool overheat = tv && r->t10 >= 450;

    command_t c;
    c.alarm = !(tv && hv && lv && ov) || overheat;

    if (!(tv && hv && ov) || overheat) {
        c.fan = false;
    } else {
        c.fan = r->occ && (r->t10 >= 280 || r->h10 >= 700);
    }

    if (!(lv && ov)) {
        c.light = false;
    } else {
        c.light = r->occ && r->l10 < 300;
    }
    return c;
}

/* Controller A: policy.md Part 5. A comparison with a missing value is false. */
command_t controller_a(const record_t *r)
{
    command_t c;
    c.fan = (r->has_t && r->t10 >= 280) || (r->has_h && r->h10 >= 700);
    c.light = r->has_l && r->l10 < 300;
    c.alarm = r->has_t && r->t10 >= 450;
    return c;
}
