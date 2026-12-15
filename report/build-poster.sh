#!/bin/sh
# Builds the A0 poster: poster.pdf (amber, the default) and the alternative colour schemes
# poster-brown.pdf and poster-petrol.pdf. pdfLaTeX, shell escape off. With poppler installed it also
# writes overview previews to previews/ (and full-size ones with FULL=1).
cd "$(dirname "$0")/poster"
for f in poster poster-brown poster-petrol; do
  pdflatex -no-shell-escape -interaction=nonstopmode $f.tex >/dev/null 2>&1
  pdflatex -no-shell-escape -interaction=nonstopmode $f.tex >/dev/null 2>&1
  grep -E "^! |POSTERCOL" $f.log | sort | uniq -c
  if command -v pdfinfo >/dev/null; then echo "$f: $(pdfinfo $f.pdf | grep Pages)"; fi
  if command -v pdftoppm >/dev/null; then
    mkdir -p ../previews
    pdftoppm -r 30 -singlefile -png $f.pdf ../previews/$f-overview
    [ -n "$FULL" ] && pdftoppm -r 100 -singlefile -png $f.pdf ../previews/$f-full
  fi
  rm -f $f.aux $f.out $f.log
done
true
