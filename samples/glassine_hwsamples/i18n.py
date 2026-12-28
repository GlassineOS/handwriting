# SPDX-License-Identifier: GPL-2.0-or-later
"""The interface's words in the device's language. The English text is the key; po/*.po, compiled by
tools/i18n. tr() translates, N_() marks a constant's text (translated with tr() when it is shown),
P_() picks a count's form, C_() says which of two equal English texts is meant. The language is the
environment's, read once. Only what is shown goes through here: what is stored, sent or compared stays
English, and the language of the writing is the person's own choice (prompts.py)."""
import gettext
import os
import time

DOMAIN = "glassine-handwriting-samples"


def N_(s):
    return s


def load(env=os.environ):
    """the catalogue of the environment's language; English (no translation) when there is none"""
    lang = env.get("LC_ALL") or env.get("LC_MESSAGES") or env.get("LANG") or ""
    try:
        if lang.split(".")[0] not in ("", "C", "POSIX"):
            return gettext.translation(DOMAIN, env.get("GLASSINE_LOCALEDIR") or "/usr/share/locale", [lang])
    except Exception:           # none for this language, or a damaged file (gettext raises many kinds)
        pass
    return gettext.NullTranslations()


_cat = load()


def tr(s):
    return _cat.gettext(s) if s else s


def P_(n, one, many):
    return _cat.ngettext(one, many, n)


def C_(context, s):
    return _cat.pgettext(context, s)


def lower(s):
    """s in small letters where English writes a label so; a translation keeps its capitals (nouns)"""
    return s.lower() if type(_cat) is gettext.NullTranslations else s


def num(s):
    """a number's text with the language's decimal mark"""
    return s.replace(".", C_("decimal mark", "."))


DAYS = ((N_("Mon"), N_("Monday")), (N_("Tue"), N_("Tuesday")), (N_("Wed"), N_("Wednesday")),
        (N_("Thu"), N_("Thursday")), (N_("Fri"), N_("Friday")), (N_("Sat"), N_("Saturday")),
        (N_("Sun"), N_("Sunday")))
MONTHS = ((N_("Jan"), N_("January")), (N_("Feb"), N_("February")), (N_("Mar"), N_("March")),
          (N_("Apr"), N_("April")), (N_("May"), N_("May")), (N_("Jun"), N_("June")), (N_("Jul"), N_("July")),
          (N_("Aug"), N_("August")), (N_("Sep"), N_("September")), (N_("Oct"), N_("October")),
          (N_("Nov"), N_("November")), (N_("Dec"), N_("December")))


def date(fmt, t):
    """time.strftime with the days' and months' names in the interface's language (musl has only English
    ones); the format is a text of the interface too: date(tr("on %-d %b"), t)"""
    for code, names, i, full in (("%a", DAYS, t.tm_wday, 0), ("%A", DAYS, t.tm_wday, 1),
                                 ("%b", MONTHS, t.tm_mon - 1, 0), ("%B", MONTHS, t.tm_mon - 1, 1)):
        fmt = fmt.replace(code, tr(names[i][full]))
    return time.strftime(fmt, t)
