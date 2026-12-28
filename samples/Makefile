# glassine-handwriting-samples: the handwriting samples app (spec 002)
# Runs on python3, PyGObject with GTK 4, pycairo and glassine_ui (py3-glassine-ui).
# make install needs python3 too: tools/i18n compiles the translations (po/*.po).
# make check runs the toolkit-free part against the recognizer (HW_BIN, default the one
# built in ../recognizer) with python3 alone.
PREFIX ?= /usr
LIB = $(PREFIX)/lib/glassine/handwriting-samples
MODELS = $(PREFIX)/share/glassine/handwriting
PY ?= python3
HW_BIN ?= ../recognizer/glassine-handwriting
LANGS = $(notdir $(wildcard prompts/*))
LOCALE = $(PREFIX)/share/locale

all:

check: export LC_ALL = C.UTF-8
check:
	$(PY) -c 'import ast, sys; [ast.parse(open(f).read(), f) for f in sys.argv[1:]]' glassine_hwsamples/*.py glassine-handwriting-samples tools/i18n tests/*.py
	$(PY) tools/i18n check
	$(PY) tests/test_i18n.py
	HW_BIN=$(HW_BIN) $(PY) tests/test_samples.py
	HW_BIN=$(HW_BIN) $(PY) tests/test_warm.py
	HW_BIN=$(HW_BIN) $(PY) tests/test_letters.py
	$(PY) tests/test_see.py
	$(PY) tests/test_layout.py
	$(PY) tests/test_write.py
	$(PY) tests/test_genstream.py
	$(PY) tests/test_inkstyle.py

install:
	install -d $(DESTDIR)$(PREFIX)/bin $(DESTDIR)$(LIB)/glassine_hwsamples
	sed 's|/usr/lib/glassine/handwriting-samples|$(LIB)|' glassine-handwriting-samples > $(DESTDIR)$(PREFIX)/bin/glassine-handwriting-samples
	chmod 755 $(DESTDIR)$(PREFIX)/bin/glassine-handwriting-samples
	install -m644 glassine_hwsamples/*.py $(DESTDIR)$(LIB)/glassine_hwsamples/
	for l in $(LANGS); do \
		install -d $(DESTDIR)$(MODELS)/$$l/prompts; \
		install -m644 prompts/$$l/* $(DESTDIR)$(MODELS)/$$l/prompts/; \
	done
	install -Dm644 org.glassine.HandwritingSamples.desktop $(DESTDIR)$(PREFIX)/share/applications/org.glassine.HandwritingSamples.desktop
	$(PY) tools/i18n compile $(DESTDIR)$(LOCALE)

.PHONY: all check install
