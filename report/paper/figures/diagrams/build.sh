#!/bin/sh
# Compiles every diagram to ../diag-*.pdf. Needs pdflatex.
cd "$(dirname "$0")"
for f in diag-*.tex; do pdflatex -interaction=nonstopmode -halt-on-error "$f" >/dev/null || { echo "FAILED $f"; tail -20 "${f%.tex}.log"; }; mv -f "${f%.tex}.pdf" .. 2>/dev/null; done
rm -f *.aux *.log
